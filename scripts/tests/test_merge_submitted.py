from __future__ import annotations

import json
import copy
from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import merge_submitted as ms

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_validate_accepts_normal_game():
    ms.validate_submission(load_fixture("game_normal.json"))  # raise しなければ OK


def test_validate_rejects_missing_game_key():
    bad = load_fixture("game_normal.json")
    del bad["game"]
    with pytest.raises(ms.SubmittedGameError):
        ms.validate_submission(bad)


def test_validate_rejects_bad_balltype():
    bad = load_fixture("game_normal.json")
    bad["atBats"][0]["ballType"] = "スライダー"
    with pytest.raises(ms.SubmittedGameError):
        ms.validate_submission(bad)


def test_validate_rejects_bad_position():
    bad = load_fixture("game_normal.json")
    bad["atBats"][0]["position"] = 12
    with pytest.raises(ms.SubmittedGameError):
        ms.validate_submission(bad)


def test_validate_rejects_bad_result():
    bad = load_fixture("game_normal.json")
    bad["atBats"][0]["result"] = "ホームスチール"
    with pytest.raises(ms.SubmittedGameError):
        ms.validate_submission(bad)


def test_load_submitted_skips_invalid(tmp_path):
    good = load_fixture("game_normal.json")
    (tmp_path / "good.json").write_text(json.dumps(good, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "broken.json").write_text("{ not json", encoding="utf-8")
    bad = copy.deepcopy(good)
    del bad["lineup"]
    (tmp_path / "invalid.json").write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")

    result = ms.load_submitted(str(tmp_path))
    assert len(result) == 1
    assert result[0]["game"]["opponent"] == "神戸グフ"


def test_load_submitted_skips_type_malformed(tmp_path):
    good = load_fixture("game_normal.json")
    (tmp_path / "good.json").write_text(json.dumps(good, ensure_ascii=False), encoding="utf-8")

    bad_atbats = copy.deepcopy(good)
    bad_atbats["atBats"] = None
    (tmp_path / "bad_atbats.json").write_text(
        json.dumps(bad_atbats, ensure_ascii=False), encoding="utf-8")

    bad_linescore = copy.deepcopy(good)
    bad_linescore["linescore"] = None
    (tmp_path / "bad_linescore.json").write_text(
        json.dumps(bad_linescore, ensure_ascii=False), encoding="utf-8")

    result = ms.load_submitted(str(tmp_path))
    assert len(result) == 1
    assert result[0]["game"]["opponent"] == "神戸グフ"


def test_game_id_for():
    assert ms.game_id_for(load_fixture("game_normal.json")) == "sub_2026-08-30_神戸グフ"


def test_game_entry_basic():
    entry = ms.game_entry_from_submission(load_fixture("game_normal.json"))
    assert entry["game_id"] == "sub_2026-08-30_神戸グフ"
    assert entry["date"] == "2026/8/30 (日)"       # 2026-08-30 は日曜
    assert entry["date_sort"] == "2026-08-30"
    assert entry["opponent"] == "神戸グフ"
    assert entry["place"] == "名谷公園野球場"
    assert entry["category"] == "練習試合"
    assert entry["score_for"] == 3      # linescore.self 2+0+1
    assert entry["score_against"] == 1  # linescore.opp 1
    assert entry["result"] == "勝ち"


def test_batting_logs_counts():
    sub = load_fixture("game_normal.json")
    roster = {"谷本大知": "1", "福田龍之介": "7", "中村駿": "19", "藤堂真雄": "2",
              "半井大稀": "3", "遠部巧大": "4", "榊原健斗": "5", "Yuito": "6", "薮中竜也": "9"}
    logs = ms.batting_logs_from_submission(sub, roster)
    by_name = {r["name"]: r for r in logs}

    tan = by_name["谷本大知"]
    assert (tan["pa"], tan["ab"], tan["h"], tan["double"], tan["hr"]) == (2, 2, 2, 1, 0)
    assert (tan["rbi"], tan["r"]) == (1, 1)
    assert (tan["sb"], tan["cs"]) == (2, 1)
    # タリーに sb/cs が無い選手は 0
    assert (by_name["藤堂真雄"]["sb"], by_name["藤堂真雄"]["cs"]) == (0, 0)
    assert tan["number"] == "1"
    assert tan["is_roster_member"] is True
    assert tan["started"] == "先発"
    assert tan["position"] == "三"

    fuk = by_name["福田龍之介"]
    assert (fuk["pa"], fuk["ab"], fuk["h"], fuk["bb"], fuk["so"]) == (2, 1, 0, 1, 0)

    nak = by_name["中村駿"]
    assert (nak["pa"], nak["ab"], nak["h"], nak["so"]) == (1, 1, 0, 1)

    tod = by_name["藤堂真雄"]
    assert (tod["pa"], tod["ab"], tod["h"], tod["hr"], tod["rbi"], tod["r"]) == (1, 1, 1, 1, 1, 1)

    han = by_name["半井大稀"]
    assert (han["pa"], han["ab"], han["sac"], han["h"]) == (1, 0, 1, 0)

    ono = by_name["遠部巧大"]
    assert (ono["pa"], ono["ab"], ono["h"], ono["error_reach"]) == (1, 1, 0, 1)

    # 打席が無かった先発(榊原/Yuito/薮中)も pa=0 の行が出る
    assert by_name["榊原健斗"]["pa"] == 0


def test_batting_logs_guest_player():
    sub = load_fixture("game_normal.json")
    sub["lineup"].append({"order": 10, "name": "助っ人太郎", "position": "控え"})
    sub["atBats"].append({"order": 10, "batter": "助っ人太郎", "inning": 2, "pa": 1,
                          "result": "単打", "position": 9, "ballType": "ゴロ", "notation": "9安ゴ"})
    roster = {"谷本大知": "1"}
    logs = ms.batting_logs_from_submission(sub, roster)
    guest = next(r for r in logs if r["name"] == "助っ人太郎")
    assert guest["is_roster_member"] is False
    assert guest["number"] == ""


def test_pitcher_by_inning_no_change():
    sub = load_fixture("game_normal.json")
    assert ms.pitcher_by_inning(sub) == {1: "中村駿", 2: "中村駿", 3: "中村駿"}


def test_pitching_logs_single_pitcher():
    sub = load_fixture("game_normal.json")
    roster = {"中村駿": "19"}
    logs = ms.pitching_logs_from_submission(sub, roster)
    assert len(logs) == 1
    p = logs[0]
    assert p["name"] == "中村駿"
    assert p["number"] == "19"
    # defense: 1回=アウト,三振,安打(1) 2回=アウト,四球,アウト  → アウト4つ
    assert p["innings"] == round(4 / 3, 4)
    assert p["h"] == 1
    assert p["so"] == 1
    assert p["bb"] == 1
    assert p["r"] == 1 and p["er"] == 1
    assert p["decision"] == "-"


def test_pitching_logs_with_change():
    sub = load_fixture("game_pitcher_change.json")
    roster = {"中村駿": "19", "半井大稀": "3"}
    logs = ms.pitching_logs_from_submission(sub, roster)
    by_name = {p["name"]: p for p in logs}
    assert set(by_name) == {"中村駿", "半井大稀"}
    # 中村: 1-2回 アウト4つ, 半井: 3回 三振1+安打(2失点) アウト1つ
    assert by_name["中村駿"]["innings"] == round(4 / 3, 4)
    assert by_name["半井大稀"]["innings"] == round(1 / 3, 4)
    assert by_name["半井大稀"]["r"] == 2
    assert by_name["半井大稀"]["h"] == 1


def test_pitching_logs_no_pitcher(capsys):
    sub = load_fixture("game_normal.json")
    sub["lineup"] = [r for r in sub["lineup"] if r["position"] != "投手"]
    sub["substitutions"] = []
    logs = ms.pitching_logs_from_submission(sub, {})
    assert logs == []
    assert "投手" in capsys.readouterr().err


def test_pitching_logs_from_manual_table_takes_priority():
    # 投手成績テーブル(紙のスコアシートに近い手入力)がある場合はそちらを正とし、
    # 守備ログからの推測(古い方式)は使わない
    sub = load_fixture("game_normal.json")
    sub["pitchers"] = [
        {"order": 1, "name": "中村駿", "outs": 7, "r": 1, "er": 1, "h": 3,
         "hr": 0, "so": 5, "bb": 1, "hbp": 0, "wp": 1, "note": "立ち上がり不安定"},
        {"order": 2, "name": "半井大稀", "outs": 2, "r": 2, "er": 0, "h": 1,
         "hr": 1, "so": 0, "bb": 0, "hbp": 1, "wp": 0, "note": ""},
    ]
    roster = {"中村駿": "19", "半井大稀": "3"}
    logs = ms.pitching_logs_from_submission(sub, roster)
    assert [p["name"] for p in logs] == ["中村駿", "半井大稀"]
    nak = logs[0]
    assert nak["innings"] == round(7 / 3, 4)
    assert (nak["r"], nak["er"], nak["h"], nak["so"], nak["bb"], nak["wp"]) == (1, 1, 3, 5, 1, 1)
    han = logs[1]
    assert (han["innings"], han["r"], han["er"], han["hr"], han["hbp"]) == (round(2 / 3, 4), 2, 0, 1, 1)
    assert han["order"] == 2


def test_pitching_logs_manual_table_blank_rows_fall_back_to_inference():
    # 投手テーブルの行はあるが名前が未入力 → 実質「投手テーブル未入力」として扱い、
    # 従来通り守備ログのイニングから推測する
    sub = load_fixture("game_normal.json")
    sub["pitchers"] = [{"order": 1, "name": "", "outs": 0}]
    logs = ms.pitching_logs_from_submission(sub, {"中村駿": "19"})
    assert len(logs) == 1 and logs[0]["name"] == "中村駿"


def test_merge_adds_one_game():
    base = load_fixture("dataset_base_min.json")
    sub = load_fixture("game_normal.json")
    merged = ms.merge(base, [sub])
    assert len(merged["games"]) == 2
    ids = {g["game_id"] for g in merged["games"]}
    assert "sub_2026-08-30_神戸グフ" in ids
    assert "900001" in ids
    # batting_logs は 既存1 + 手入力9人 = 10
    assert len(merged["batting_logs"]) == 1 + 9
    assert any(b["game_id"] == "sub_2026-08-30_神戸グフ" for b in merged["batting_logs"])
    assert any(p["game_id"] == "sub_2026-08-30_神戸グフ" for p in merged["pitching_logs"])


def test_merge_is_idempotent():
    base = load_fixture("dataset_base_min.json")
    sub = load_fixture("game_normal.json")
    once = ms.merge(base, [sub])
    twice = ms.merge(once, [sub])
    assert once == twice


def test_merge_replaces_same_id():
    base = load_fixture("dataset_base_min.json")
    sub = load_fixture("game_normal.json")
    merged1 = ms.merge(base, [sub])
    sub2 = load_fixture("game_normal.json")
    sub2["linescore"]["self"] = [9, 0, 0, None, None, None, None]  # スコア修正
    merged2 = ms.merge(merged1, [sub2])
    g = next(x for x in merged2["games"] if x["game_id"] == "sub_2026-08-30_神戸グフ")
    assert g["score_for"] == 9
    assert len([x for x in merged2["games"] if x["game_id"] == "sub_2026-08-30_神戸グフ"]) == 1


def test_main_writes_valid_output(tmp_path):
    base_path = FIXTURES / "dataset_base_min.json"
    sub_dir = tmp_path / "submitted"
    sub_dir.mkdir()
    (sub_dir / "g.json").write_text(
        json.dumps(load_fixture("game_normal.json"), ensure_ascii=False), encoding="utf-8")
    (sub_dir / "broken.json").write_text("{oops", encoding="utf-8")
    out_path = tmp_path / "merged.json"

    rc = ms.main(["--base", str(base_path), "--submitted", str(sub_dir), "--out", str(out_path)])
    assert rc == 0
    data = json.loads(out_path.read_text(encoding="utf-8"))
    assert len(data["games"]) == 2                      # 壊れたファイルは無視
    assert out_path.read_text(encoding="utf-8").count("\n") == 0  # コンパクト1行


def test_main_never_shrinks_games(tmp_path):
    """不正データだらけでも既存 games を減らさない"""
    base_path = FIXTURES / "dataset_base_min.json"
    sub_dir = tmp_path / "submitted"
    sub_dir.mkdir()
    (sub_dir / "a.json").write_text("not json", encoding="utf-8")
    out_path = tmp_path / "merged.json"
    rc = ms.main(["--base", str(base_path), "--submitted", str(sub_dir), "--out", str(out_path)])
    assert rc == 0
    data = json.loads(out_path.read_text(encoding="utf-8"))
    assert len(data["games"]) == 1


# --- FIX 1: ダブルヘッダー(同日同カード2試合)の game_id 衝突 ---

def test_doubleheader_distinct_ids(tmp_path):
    g1 = load_fixture("game_normal.json")
    g2 = load_fixture("game_normal.json")
    g2["linescore"]["self"] = [5, 0, 0, None, None, None, None]  # 2試合目はスコアが違う
    (tmp_path / "2026-08-30_神戸グフ_1.json").write_text(
        json.dumps(g1, ensure_ascii=False), encoding="utf-8")
    (tmp_path / "2026-08-30_神戸グフ_2.json").write_text(
        json.dumps(g2, ensure_ascii=False), encoding="utf-8")

    merged = ms.merge(load_fixture("dataset_base_min.json"), ms.load_submitted(str(tmp_path)))

    assert len(merged["games"]) == 3
    ids = [g["game_id"] for g in merged["games"]]
    assert "sub_2026-08-30_神戸グフ_1" in ids
    assert "sub_2026-08-30_神戸グフ_2" in ids  # 別 ID になっている

    for gid in ("sub_2026-08-30_神戸グフ_1", "sub_2026-08-30_神戸グフ_2"):
        tan = [b for b in merged["batting_logs"]
               if b["game_id"] == gid and b["name"] == "谷本大知"]
        assert len(tan) == 1          # 二重計上されていない
        assert tan[0]["pa"] == 2


# --- FIX 2a: JSON として妥当だが converter が参照するフィールドが壊れたファイル ---

def test_validate_rejects_bad_date():
    bad = load_fixture("game_normal.json")
    bad["game"]["date"] = "2026/08/30"
    with pytest.raises(ms.SubmittedGameError):
        ms.validate_submission(bad)


def test_validate_rejects_nonnumeric_linescore():
    bad = load_fixture("game_normal.json")
    bad["linescore"]["self"] = [1, "x", None, None, None, None, None]
    with pytest.raises(ms.SubmittedGameError):
        ms.validate_submission(bad)


def test_validate_rejects_missing_atbat_order():
    bad = load_fixture("game_normal.json")
    del bad["atBats"][0]["order"]
    with pytest.raises(ms.SubmittedGameError):
        ms.validate_submission(bad)


def test_load_submitted_skips_all_malformed_shapes(tmp_path):
    good = load_fixture("game_normal.json")
    (tmp_path / "good.json").write_text(
        json.dumps(good, ensure_ascii=False), encoding="utf-8")

    bad_date = copy.deepcopy(good)
    bad_date["game"]["date"] = "bad"
    (tmp_path / "bad_date.json").write_text(
        json.dumps(bad_date, ensure_ascii=False), encoding="utf-8")

    bad_linescore = copy.deepcopy(good)
    bad_linescore["linescore"]["self"] = None
    (tmp_path / "bad_linescore.json").write_text(
        json.dumps(bad_linescore, ensure_ascii=False), encoding="utf-8")

    bad_atbat = copy.deepcopy(good)
    del bad_atbat["atBats"][0]["order"]
    (tmp_path / "bad_atbat.json").write_text(
        json.dumps(bad_atbat, ensure_ascii=False), encoding="utf-8")

    bad_tally = copy.deepcopy(good)
    bad_tally["playerTally"] = {"x": 5}
    (tmp_path / "bad_tally.json").write_text(
        json.dumps(bad_tally, ensure_ascii=False), encoding="utf-8")

    result = ms.load_submitted(str(tmp_path))
    assert len(result) == 1
    assert result[0]["game"]["opponent"] == "神戸グフ"


# --- FIX 2b: merge() が1試合の変換失敗を隔離する ---

def test_merge_isolates_a_bad_submission():
    base = load_fixture("dataset_base_min.json")
    good = load_fixture("game_normal.json")

    # validate_submission は通る(substitutions は list)が、
    # pitcher_by_inning が detail.rsplit(...) で落ちる形
    bad = load_fixture("game_normal.json")
    bad["substitutions"] = [{"type": "def", "from": "3回", "detail": 12345}]
    ms.validate_submission(bad)  # ここでは落ちないことを確認
    bad["_stem"] = "2026-08-30_神戸グフ_bad"  # good とは別 game_id にして隔離経路を通す

    merged = ms.merge(base, [good, bad])
    assert len(merged["games"]) == 2  # base 1 + good 1、bad は隔離された
    ids = {g["game_id"] for g in merged["games"]}
    assert "sub_2026-08-30_神戸グフ" in ids


# --- FIX 6: 生成行のキー集合が本番 dataset.json と一致する ---

def test_generated_rows_match_dataset_schema():
    d = json.loads(
        (Path(__file__).resolve().parents[2] / "data" / "dataset.json").read_text(encoding="utf-8"))
    ref_bat = d["batting_logs"][0]
    ref_pit = d["pitching_logs"][0]

    roster = ms.roster_index(d)
    sub = load_fixture("game_normal.json")
    gen_bat = ms.batting_logs_from_submission(sub, roster)
    gen_pit = ms.pitching_logs_from_submission(sub, roster)

    # 送信試合の batting_logs は pa_log を追加で持つ(teams.one由来には無い)。それ以外は完全一致
    assert set(gen_bat[0]) - {"pa_log"} == set(ref_bat)
    assert set(gen_pit[0]) == set(ref_pit)


# ===== pa_log / スプレーチャート(打球方向) =====

def test_batting_logs_have_pa_log():
    sub = load_fixture("game_normal.json")
    roster = {"谷本大知": "1", "福田龍之介": "7", "中村駿": "19", "藤堂真雄": "2",
              "半井大稀": "3", "遠部巧大": "4"}
    logs = ms.batting_logs_from_submission(sub, roster)
    by = {r["name"]: r for r in logs}
    assert by["谷本大知"]["pa_log"] == ["6安ゴ", "7二直"]
    assert by["福田龍之介"]["pa_log"] == ["4ゴ", "四球"]
    assert by["中村駿"]["pa_log"] == ["三振"]
    assert by["藤堂真雄"]["pa_log"] == ["8本飛"]
    assert by["遠部巧大"]["pa_log"] == ["5失ゴ"]
    # 打席のない先発は空
    assert by["榊原健斗"]["pa_log"] == []


def test_direction_from_position_right_and_left():
    assert ms._direction_from_position(5, "右") == "引っ張り"
    assert ms._direction_from_position(7, "右") == "引っ張り"
    assert ms._direction_from_position(8, "右") == "センター"
    assert ms._direction_from_position(9, "右") == "流し"
    # 左打者は引っ張り/流しが反転
    assert ms._direction_from_position(9, "左") == "引っ張り"
    assert ms._direction_from_position(7, "左") == "流し"
    assert ms._direction_from_position(8, "左") == "センター"


def test_batted_balls_from_submission():
    sub = load_fixture("game_normal.json")
    bats = {"谷本大知": "右", "福田龍之介": "右", "藤堂真雄": "右", "遠部巧大": "右"}
    bb = ms.batted_balls_from_submission(sub, bats)
    # 三振・四球・犠打は打球なし → 入らない
    assert set(bb) == {"谷本大知", "福田龍之介", "藤堂真雄", "遠部巧大"}
    assert bb["谷本大知"] == [
        {"direction": "引っ張り", "type": "ゴロ", "hit": True, "src": "app"},
        {"direction": "引っ張り", "type": "ライナー", "hit": True, "src": "app"},
    ]
    # 本塁打は安打、失策出塁は非安打
    assert bb["藤堂真雄"] == [{"direction": "センター", "type": "フライ", "hit": True, "src": "app"}]
    assert bb["福田龍之介"] == [{"direction": "流し", "type": "ゴロ", "hit": False, "src": "app"}]
    assert bb["遠部巧大"] == [{"direction": "引っ張り", "type": "ゴロ", "hit": False, "src": "app"}]


def test_batted_balls_skips_missing_balltype():
    sub = load_fixture("game_normal.json")
    sub["atBats"].append({"order": 7, "batter": "榊原健斗", "inning": 5, "pa": 1,
                          "result": "単打", "position": 3, "ballType": None, "notation": "3安"})
    bb = ms.batted_balls_from_submission(sub, {})
    assert "榊原健斗" not in bb  # ballType が無いのでスプレー対象外


def test_merge_appends_to_detail_2026_and_is_idempotent():
    base = load_fixture("dataset_base_min.json")
    base["detail_2026"] = {
        "谷本大知": {"batting": {"batted_balls": [{"direction": "センター", "type": "ゴロ"}],
                                "risp": {"pa": 0, "h": 0}, "two_strike": {"pa": 0, "h": 0}}}
    }
    sub = load_fixture("game_normal.json")
    once = ms.merge(base, [sub])
    tan = once["detail_2026"]["谷本大知"]["batting"]["batted_balls"]
    # Excel由来1件(src無し) + アプリ由来2件(src=app)
    assert sum(1 for x in tan if x.get("src") == "app") == 2
    assert sum(1 for x in tan if "src" not in x) == 1
    # 新規選手(藤堂)にも detail_2026 が作られる
    assert "藤堂真雄" in once["detail_2026"]
    # 冪等: もう一度マージしても増えない
    twice = ms.merge(once, [sub])
    assert twice == once


def test_merge_skips_detail_for_non_2026_game():
    base = load_fixture("dataset_base_min.json")
    base["detail_2026"] = {}
    sub = load_fixture("game_normal.json")
    sub["game"]["date"] = "2025-08-30"
    merged = ms.merge(base, [sub])
    assert merged["detail_2026"] == {}  # 2025年の試合は detail に足さない


# ===== v2: 内野安打・併殺打 / 試合区分 / 勝敗・球数 / 選手名簿 =====

def _sub_with_atbats(extra):
    sub = load_fixture("game_normal.json")
    sub["atBats"].extend(extra)
    return sub


def test_infield_hit_counts_as_single_hit():
    sub = _sub_with_atbats([{"order": 7, "batter": "榊原健斗", "inning": 2, "pa": 1,
                             "result": "内野安打", "position": 6, "ballType": "ゴロ", "notation": "6内安ゴ"}])
    ms.validate_submission(sub)
    rows = {r["name"]: r for r in ms.batting_logs_from_submission(sub, {})}
    r = rows["榊原健斗"]
    assert (r["pa"], r["ab"], r["h"], r["double"], r["gdp"]) == (1, 1, 1, 0, 0)
    assert r["pa_log"] == ["6内安ゴ"]
    balls = ms.batted_balls_from_submission(sub, {"榊原健斗": "左"})["榊原健斗"]
    assert balls == [{"direction": "流し", "type": "ゴロ", "hit": True, "src": "app"}]


def test_double_play_counts_gdp_and_at_bat():
    sub = _sub_with_atbats([{"order": 8, "batter": "Yuito", "inning": 2, "pa": 1,
                             "result": "併殺打", "position": 6, "ballType": "ゴロ"}])
    ms.validate_submission(sub)
    r = {x["name"]: x for x in ms.batting_logs_from_submission(sub, {})}["Yuito"]
    assert (r["pa"], r["ab"], r["h"], r["gdp"]) == (1, 1, 0, 1)
    assert r["pa_log"] == ["6併ゴ"]  # notation が無くても組み立てる
    balls = ms.batted_balls_from_submission(sub, {})["Yuito"]
    assert balls[0]["hit"] is False


def test_defense_double_play_is_valid_and_counts_two_outs_in_fallback():
    sub = load_fixture("game_normal.json")
    sub["defense"].append({"seq": 7, "inning": 3, "result": "併殺", "fielder": 6, "ballType": "ゴロ", "runsAllowed": 0})
    ms.validate_submission(sub)
    rows = ms.pitching_logs_from_submission(sub, {})
    assert rows[0]["innings"] == 2.0  # アウト3 + 三振1 + 併殺2 = 6アウト


def test_game_category_from_submission():
    sub = load_fixture("game_normal.json")
    assert ms.game_entry_from_submission(sub)["category"] == "練習試合"  # 旧データは練習試合扱い
    sub["game"]["category"] = "公式戦"
    assert ms.game_entry_from_submission(sub)["category"] == "公式戦"
    sub["game"]["category"] = "リーグ戦"
    assert ms.game_entry_from_submission(sub)["category"] == "公式戦"
    sub["game"]["category"] = "謎"
    assert ms.game_entry_from_submission(sub)["category"] == "練習試合"


def test_manual_pitching_decision_and_pitches():
    sub = load_fixture("game_normal.json")
    sub["pitchers"] = [
        {"order": 1, "name": "中村駿", "outs": 15, "r": 1, "er": 1, "decision": "勝", "pitches": 78},
        {"order": 2, "name": "藤原湧", "outs": 6, "decision": "S", "pitches": "31"},
        {"order": 3, "name": "末光弘明", "outs": 0, "decision": "謎"},
    ]
    rows = ms.pitching_logs_from_submission(sub, {})
    assert [(r["decision"], r["pitches"]) for r in rows] == [("勝", 78), ("S", 31), ("-", 0)]


def test_roster_file_is_not_loaded_as_game(tmp_path):
    (tmp_path / "0000-00-00_roster.json").write_text(json.dumps({"players": []}), encoding="utf-8")
    (tmp_path / "g.json").write_text(json.dumps(load_fixture("game_normal.json"), ensure_ascii=False), encoding="utf-8")
    assert len(ms.load_submitted(str(tmp_path))) == 1
    assert ms.load_roster(str(tmp_path)) == {"players": []}


def test_load_roster_missing_or_broken(tmp_path):
    assert ms.load_roster(str(tmp_path)) is None
    (tmp_path / "0000-00-00_roster.json").write_text("{ broken", encoding="utf-8")
    assert ms.load_roster(str(tmp_path)) is None


def _base_players():
    return {"players": [{"number": "1", "name": "谷本大知", "main_info": "内野手 / 右右 / 24歳", "position": "内野手",
                         "sub_position": "投手", "throw_bat": "右投 / 右打", "role_and_join_year": "2024年度入団",
                         "career": "-", "pr": "チームの顔"},
                        {"number": "72", "name": "将軍", "main_info": "コーチ / 右右 / 498歳",
                         "position": "スタッフ（選手以外）", "sub_position": "", "throw_bat": "右投 / 右打",
                         "role_and_join_year": "記録員", "career": "-", "pr": "-"}],
            "games": [], "batting_logs": [], "pitching_logs": []}


def test_apply_roster_edit_add_retire_and_idempotent():
    roster = {"players": [
        {"key": "谷本大知", "name": "谷本大知", "number": "10", "throws": "右", "bats": "左", "pr": "新しい紹介"},
        {"key": "将軍", "name": "将軍", "active": False},
        {"key": "new_abc", "name": "新人太郎", "number": "50", "position": "外野手", "throws": "左", "bats": "左",
         "age": "22", "role_and_join_year": "2026年度入団", "pr": ""},
    ]}
    out = ms.merge(_base_players(), [], roster)
    by = {p["name"]: p for p in out["players"]}
    t = by["谷本大知"]
    assert (t["number"], t["throw_bat"], t["main_info"], t["pr"], t["active"]) == \
        ("10", "右投 / 左打", "内野手 / 右左 / 24歳", "新しい紹介", True)
    assert by["将軍"]["active"] is False and by["将軍"]["main_info"] == "コーチ / 右右 / 498歳"
    n = by["新人太郎"]
    assert (n["number"], n["main_info"], n["throw_bat"], n["pr"], n["career"]) == \
        ("50", "外野手 / 左左 / 22歳", "左投 / 左打", "-", "-")
    assert ms.roster_index(out)["新人太郎"] == "50"
    out2 = ms.merge(out, [], roster)
    assert out2["players"] == out["players"]


def test_new_roster_player_gets_number_in_batting_logs():
    base = _base_players()
    roster = {"players": [{"key": "new_x", "name": "新人太郎", "number": "50", "position": "外野手"}]}
    sub = load_fixture("game_normal.json")
    sub["lineup"][0]["name"] = "新人太郎"
    for ab in sub["atBats"]:
        if ab["order"] == 1:
            ab["batter"] = "新人太郎"
    sub["_stem"] = "2026-08-30_神戸グフ"
    out = ms.merge(base, [sub], roster)
    row = next(b for b in out["batting_logs"] if b["name"] == "新人太郎")
    assert row["number"] == "50" and row["is_roster_member"] is True


def test_game_entry_has_linescore_trimmed_and_first_attack():
    sub = load_fixture("game_normal.json")
    sub["game"]["firstAttack"] = False
    sub["linescore"] = {"self": [1, 0, 2, None, None], "opp": [0, 3, 0, None, None]}
    e = ms.game_entry_from_submission(sub)
    assert e["linescore"] == {"first": "opp", "self": [1, 0, 2], "opp": [0, 3, 0]}
    assert (e["score_for"], e["score_against"]) == (3, 3)


def test_game_entry_linescore_keeps_unplayed_bottom_as_none():
    sub = load_fixture("game_normal.json")
    sub["game"]["firstAttack"] = False
    sub["linescore"] = {"self": [4, 0, None], "opp": [0, 1, 0]}
    e = ms.game_entry_from_submission(sub)
    assert e["linescore"] == {"first": "opp", "self": [4, 0, None], "opp": [0, 1, 0]}


# ---- 2026-12 要望: 登録名の変更・助っ人・打順画面での交代 ----

def test_rename_moves_past_stats_and_old_submissions_to_new_name():
    base = _base_players()
    base["batting_logs"] = [{"game_id": "g1", "number": "1", "name": "谷本大知", "pa": 4, "h": 2}]
    base["detail_2026"] = {"谷本大知": {"batting": {"batted_balls": [{"direction": "左"}]}}}
    roster = {"players": [{"key": "谷本大知", "name": "谷本", "number": "1", "throws": "右", "bats": "右"}]}
    sub = load_fixture("game_normal.json")  # 改名前に記録した試合（旧名のまま）
    sub["_stem"] = "2026-08-30_神戸グフ"
    out = ms.merge(base, [sub], roster)
    names = {p["name"] for p in out["players"]}
    assert "谷本" in names and "谷本大知" not in names
    logs = [b for b in out["batting_logs"] if b["name"] == "谷本"]
    assert len(logs) == 2 and not [b for b in out["batting_logs"] if b["name"] == "谷本大知"]
    new_row = next(b for b in logs if b["game_id"] != "g1")
    assert new_row["is_roster_member"] is True and new_row["number"] == "1" and new_row["sb"] == 2
    assert "谷本" in out["detail_2026"] and "谷本大知" not in out["detail_2026"]
    # 何度マージしても同じ（冪等）
    assert ms.merge(out, [sub], roster)["batting_logs"] == out["batting_logs"]


def test_rename_of_added_player_uses_former_names():
    base = _base_players()
    roster = {"players": [{"key": "new_x", "name": "新人二郎", "former_names": ["新人太郎"], "number": "50"}]}
    sub = load_fixture("game_normal.json")
    sub["lineup"][0]["name"] = "新人太郎"
    for ab in sub["atBats"]:
        if ab["order"] == 1:
            ab["batter"] = "新人太郎"
    sub["playerTally"]["新人太郎"] = sub["playerTally"].pop("谷本大知")
    sub["_stem"] = "2026-08-30_神戸グフ"
    out = ms.merge(base, [sub], roster)
    assert {b["name"] for b in out["batting_logs"]} >= {"新人二郎"}
    assert not [b for b in out["batting_logs"] if b["name"] == "新人太郎"]


def test_helpers_are_not_in_player_or_team_stats():
    sub = load_fixture("game_normal.json")
    sub["_stem"] = "2026-08-30_神戸グフ"
    sub["lineup"][1]["helper"] = True          # 2番 福田龍之介 を助っ人扱い
    helper = sub["lineup"][1]["name"]
    sub["playerTally"][helper] = {"rbi": 3, "run": 1}
    sub["pitchers"] = [{"order": 1, "name": helper, "outs": 9, "r": 1}, {"order": 2, "name": "中村駿", "outs": 12}]
    logs = ms.batting_logs_from_submission(sub, {})
    assert helper not in {r["name"] for r in logs}
    assert helper not in {r["name"] for r in ms.pitching_logs_from_submission(sub, {})}
    assert helper not in ms.batted_balls_from_submission(sub, {})
    # helpers 一覧だけで指定されていても除外する
    sub2 = load_fixture("game_normal.json"); sub2["_stem"] = sub["_stem"]; sub2["helpers"] = [helper]
    assert helper not in {r["name"] for r in ms.batting_logs_from_submission(sub2, {})}


def test_pinch_hitter_row_with_same_order_is_substitute():
    sub = load_fixture("game_normal.json")
    sub["_stem"] = "2026-08-30_神戸グフ"
    last = max(r["order"] for r in sub["lineup"])
    sub["lineup"].append({"order": last, "name": "代打太郎", "position": "代打"})
    sub["atBats"].append({"order": last, "batter": "代打太郎", "inning": 7, "pa": 1, "result": "単打",
                          "position": 8, "ballType": "ライナー", "notation": "8安直"})
    logs = {r["name"]: r for r in ms.batting_logs_from_submission(sub, {})}
    ph = logs["代打太郎"]
    assert (ph["order"], ph["started"], ph["position"], ph["pa"], ph["h"]) == (last, "途中", "打", 1, 1)
    starter = next(r for r in sub["lineup"] if r["order"] == last and r["name"] != "代打太郎")["name"]
    assert logs[starter]["started"] == "先発"
