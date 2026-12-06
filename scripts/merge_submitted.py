"""submitted-games/*.json を data/dataset.json にマージするスクリプト。

使い方:
    python scripts/merge_submitted.py --base data/dataset.json \
        --submitted submitted-games --out /tmp/merged.json

ローカルでも GitHub Actions でも同じものを使う。冪等(何度実行しても同じ結果)。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

from pos_maps import (
    POS_FULL_TO_SHORT, NUM_TO_SHORT, BATTED_BALL_TYPES, OFF_RESULTS, DEF_RESULTS,
    HIT_RESULTS,
)

# 入力アプリの打球タイプ -> 成績ポータル(detail_2026)の type 表記
TYPE_TO_DETAIL = {"ゴロ": "ゴロ", "フライ": "フライ", "ライナー": "ライナー", "内野フライ": "内フライ"}

# 打球が「飛んだ」= スプレーチャート/打席内容の対象になる結果
BATTED_RESULTS = {"アウト", "単打", "内野安打", "二塁打", "三塁打", "本塁打", "失策出塁", "併殺打"}

# 試合区分。入力アプリの選択肢(練習試合 / 公式戦=リーグ戦)を teams.one 由来データと同じ語彙に揃える
GAME_CATEGORIES = {"練習試合": "練習試合", "公式戦": "公式戦", "リーグ戦": "公式戦"}

# 投手の勝敗記号(teams.one 由来データと同じ)
PITCH_DECISIONS = {"勝", "負", "S", "H"}

# 選手名簿ファイル。submitted-games/ に試合と同居させる(送信 Worker の id 形式 YYYY-MM-DD_xxx に合わせるため日付部は 0000-00-00)
ROSTER_PREFIX = "0000-00-00_"
ROSTER_STEM = ROSTER_PREFIX + "roster"

# 守備位置(1-9) -> 打球方向。打者の左右で引っ張り/流しが入れ替わる。
_DIR_RIGHT = {5: "引っ張り", 6: "引っ張り", 7: "引っ張り",
              1: "センター", 2: "センター", 8: "センター",
              3: "流し", 4: "流し", 9: "流し"}
_DIR_LEFT = {3: "引っ張り", 4: "引っ張り", 9: "引っ張り",
             1: "センター", 2: "センター", 8: "センター",
             5: "流し", 6: "流し", 7: "流し"}


def _direction_from_position(pos: int, bats: str) -> str:
    table = _DIR_LEFT if bats == "左" else _DIR_RIGHT
    return table.get(int(pos), "センター")


class SubmittedGameError(Exception):
    """submitted-game JSON が期待する形をしていない。"""


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise SubmittedGameError(msg)


def validate_submission(obj: dict) -> None:
    _require(isinstance(obj, dict), "トップレベルが object でない")
    for key in ("game", "lineup", "atBats", "defense", "playerTally", "linescore"):
        _require(key in obj, f"必須キー '{key}' が無い")
    g = obj["game"]
    for key in ("date", "opponent", "firstAttack"):
        _require(key in g, f"game.{key} が無い")
    _require(
        isinstance(g.get("date"), str) and re.match(r"^\d{4}-\d{2}-\d{2}$", g["date"]) is not None,
        f"game.date が YYYY-MM-DD 形式でない: {g.get('date')}",
    )
    _require(isinstance(obj["lineup"], list) and obj["lineup"], "lineup が空か list でない")
    for row in obj["lineup"]:
        _require(isinstance(row, dict), "lineup 行が object でない")
        _require({"order", "name"} <= set(row), "lineup 行に order/name が無い")
    _require(isinstance(obj["atBats"], list), "atBats が list でない")
    for ab in obj["atBats"]:
        _require(isinstance(ab, dict), "atBats 行が object でない")
        _require(
            "order" in ab and isinstance(ab["order"], int) and not isinstance(ab["order"], bool),
            "atBats 行に整数の order が無い",
        )
        _require(ab.get("result") in OFF_RESULTS, f"atBats.result が不正: {ab.get('result')}")
        pos = ab.get("position")
        _require(pos is None or pos in NUM_TO_SHORT, f"atBats.position が不正: {pos}")
        bt = ab.get("ballType")
        _require(bt is None or bt in BATTED_BALL_TYPES, f"atBats.ballType が不正: {bt}")
    _require(isinstance(obj["defense"], list), "defense が list でない")
    for dp in obj["defense"]:
        _require(isinstance(dp, dict), "defense 行が object でない")
        _require(
            "inning" in dp and isinstance(dp["inning"], int) and not isinstance(dp["inning"], bool),
            "defense 行に整数の inning が無い",
        )
        _require(dp.get("result") in DEF_RESULTS, f"defense.result が不正: {dp.get('result')}")
        f = dp.get("fielder")
        _require(f is None or f in NUM_TO_SHORT, f"defense.fielder が不正: {f}")
    _require(isinstance(obj.get("playerTally", {}), dict), "playerTally が object でない")
    for k, v in obj.get("playerTally", {}).items():
        _require(isinstance(v, dict), f"playerTally.{k} が object でない")
    ls = obj["linescore"]
    _require(isinstance(ls, dict), "linescore が object でない")
    _require("self" in ls and "opp" in ls, "linescore.self/opp が無い")
    for side in ("self", "opp"):
        _require(isinstance(ls[side], list), f"linescore.{side} が list でない")
        for x in ls[side]:
            _require(
                x is None or (isinstance(x, (int, float)) and not isinstance(x, bool)),
                f"linescore.{side} に数値でない要素: {x!r}",
            )
    if "substitutions" in obj:
        _require(isinstance(obj["substitutions"], list), "substitutions が list でない")


def load_submitted(dirpath: str) -> list[dict]:
    out: list[dict] = []
    for path in sorted(Path(dirpath).glob("*.json")):
        if path.stem.startswith(ROSTER_PREFIX):
            continue  # 名簿など試合以外のファイル(load_roster が読む)
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
            validate_submission(obj)
        except (json.JSONDecodeError, SubmittedGameError, TypeError, AttributeError, ValueError) as e:
            print(f"[skip] {path.name}: {e}", file=sys.stderr)
            continue
        obj["_stem"] = path.stem
        out.append(obj)
    return out


_WD = ["月", "火", "水", "木", "金", "土", "日"]


def _jp_date(iso: str) -> tuple[str, str]:
    y, m, d = (int(x) for x in iso.split("-"))
    wd = _WD[date(y, m, d).weekday()]
    return f"{y}/{m}/{d} ({wd})", f"{y:04d}-{m:02d}-{d:02d}"


def _safe_slug(opponent: str) -> str:
    # ファイル名/ID に使えない文字だけ除去。日本語はそのまま(GitHub は UTF-8 ファイル名可)
    bad = set('/\\:*?"<>|')
    s = "".join(c for c in opponent if c not in bad).strip().replace(" ", "-")
    return s or "unknown"


def game_id_for(sub: dict) -> str:
    stem = sub.get("_stem")
    if stem:
        return f"sub_{stem}"
    g = sub["game"]
    return f"sub_{g['date']}_{_safe_slug(g['opponent'])}"


def _linescore_total(arr: list) -> int:
    return sum(int(x) for x in arr if x is not None)


def game_entry_from_submission(sub: dict) -> dict:
    g = sub["game"]
    disp, sort = _jp_date(g["date"])
    sf = _linescore_total(sub["linescore"]["self"])
    sa = _linescore_total(sub["linescore"]["opp"])
    result = "勝ち" if sf > sa else ("負け" if sf < sa else "引分け")
    return {
        "game_id": game_id_for(sub),
        "date": disp,
        "date_sort": sort,
        "category": GAME_CATEGORIES.get(g.get("category") or "", "練習試合"),
        "opponent": g["opponent"],
        "place": g.get("place", ""),
        "result": result,
        "score_for": sf,
        "score_against": sa,
        "linescore": linescore_from_submission(sub),
    }


def linescore_from_submission(sub: dict) -> dict:
    """入力アプリの linescore を {first, self, opp} に。末尾の未実施(None)は落とす。"""
    ls = sub["linescore"]
    rows = [[None if x is None else int(x) for x in ls[k]] for k in ("self", "opp")]
    n = max((i + 1 for row in rows for i, v in enumerate(row) if v is not None), default=0)
    first = "self" if sub["game"].get("firstAttack") else "opp"
    return {"first": first, "self": rows[0][:n], "opp": rows[1][:n]}


BATTING_ZERO_FIELDS = (
    "pa", "ab", "h", "hr", "rbi", "r", "sb", "double", "triple",
    "risp_ab", "risp_h", "so", "bb", "hbp", "sac", "sf", "gdp",
    "error_reach", "e", "cs", "cs_catcher",
)


def roster_index(base_dataset: dict) -> dict:
    return {p["name"]: str(p.get("number", "")) for p in base_dataset.get("players", [])}


def roster_bats(base_dataset: dict) -> dict:
    """選手名 -> '右' | '左'。throw_bat('右投 / 右打' 等)から判定。不明は '右'。"""
    out: dict = {}
    for p in base_dataset.get("players", []):
        tb = str(p.get("throw_bat", ""))
        out[p["name"]] = "左" if "左打" in tb else "右"
    return out


def _pa_notation(ab: dict) -> str:
    """1打席の表記。書き出しJSONの notation をそのまま使い、無ければ最小限を組む。"""
    n = ab.get("notation")
    if isinstance(n, str) and n:
        return n
    res = ab.get("result", "")
    if res in ("四球", "死球", "三振", "犠打", "犠飛"):
        return res
    pos = ab.get("position")
    tc = {"ゴロ": "ゴ", "フライ": "飛", "ライナー": "直", "内野フライ": "内"}.get(ab.get("ballType"), "")
    short = {"単打": "安", "内野安打": "内安", "二塁打": "二", "三塁打": "三", "本塁打": "本",
             "失策出塁": "失", "併殺打": "併"}.get(res, "")
    return f"{'' if pos is None else pos}{short}{tc}"


SUB_POSITIONS = ("代打", "代走", "守備")


def helper_names(sub: dict) -> set:
    """助っ人(チーム成績・個人成績に残さない選手)の名前。lineup の helper フラグと helpers 一覧の両方を見る。"""
    names = {str(n) for n in (sub.get("helpers") or []) if n}
    names |= {r["name"] for r in sub.get("lineup", []) if isinstance(r, dict) and r.get("helper") and r.get("name")}
    return names


def batted_balls_from_submission(sub: dict, bats: dict) -> dict:
    """選手名 -> [{direction, type, hit, src:'app'}]。打球が飛んで守備位置と打球タイプが
    両方ある打席だけをスプレーチャート用に集計する。hit=安打かどうか(太線/細線の出し分け用)。"""
    lineup_by_order = {r["order"]: r for r in sub["lineup"]}
    helpers = helper_names(sub)
    out: dict = {}
    for ab in sub["atBats"]:
        if ab.get("result") not in BATTED_RESULTS:
            continue
        pos = ab.get("position")
        bt = ab.get("ballType")
        if pos is None or bt is None:
            continue
        name = ab.get("batter") or lineup_by_order.get(ab["order"], {}).get("name", "")
        if not name or name in helpers:
            continue
        out.setdefault(name, []).append({
            "direction": _direction_from_position(pos, bats.get(name, "右")),
            "type": TYPE_TO_DETAIL.get(bt, bt),
            "hit": ab.get("result") in HIT_RESULTS,
            "src": "app",
        })
    return out


def _blank_batting(game_id: str, name: str, roster: dict) -> dict:
    row = {
        "game_id": game_id,
        "number": roster.get(name, ""),
        "name": name,
        "is_roster_member": name in roster,
        "started": "先発",
        "order": 0,
        "position": "",
        "pa_log": [],
    }
    for f in BATTING_ZERO_FIELDS:
        row[f] = 0
    return row


def batting_logs_from_submission(sub: dict, roster: dict) -> list[dict]:
    game_id = game_id_for(sub)
    tally = sub.get("playerTally", {})

    # order -> (name, position短縮) を lineup から。同 order で name が複数(交代)なら
    # atBats の batter を優先し、行を分ける
    lineup_by_order = {r["order"]: r for r in sub["lineup"]}
    subbed_in = {s.get("order") for s in sub.get("substitutions", []) if s.get("type") == "bat"}
    helpers = helper_names(sub)
    # 打順画面で「代打・代走・守備」として入れた選手は途中出場。名前ごとの守備位置も lineup から引く
    row_by_name = {}
    for lr in sub["lineup"]:
        if lr.get("name") and lr["name"] not in row_by_name:
            row_by_name[lr["name"]] = lr

    def started_of(lr: dict) -> str:
        return "途中" if lr.get("position") in SUB_POSITIONS else "先発"

    rows: dict[str, dict] = {}

    def ensure(name: str, order: int, position: str, started: str) -> dict:
        if name not in rows:
            r = _blank_batting(game_id, name, roster)
            r["order"] = order
            r["position"] = position
            r["started"] = started
            rows[name] = r
        return rows[name]

    # まず lineup の全員を pa=0 で用意
    for lr in sub["lineup"]:
        if lr["name"] in helpers:
            continue
        short = POS_FULL_TO_SHORT.get(lr.get("position", ""), "")
        ensure(lr["name"], lr["order"], short, started_of(lr))

    # atBats を打者ごとに集計(打席順に)
    for ab in sorted(sub["atBats"], key=lambda a: (a.get("order", 0), a.get("pa", 0))):
        name = ab.get("batter") or lineup_by_order.get(ab["order"], {}).get("name", "")
        if not name or name in helpers:
            continue
        started = "途中" if ab["order"] in subbed_in and name not in {l["name"] for l in sub["lineup"]} else "先発"
        lr = row_by_name.get(name) or lineup_by_order.get(ab["order"], {})
        short = POS_FULL_TO_SHORT.get(lr.get("position", ""), "")
        row = ensure(name, ab["order"], short, started)
        row.setdefault("pa_log", []).append(_pa_notation(ab))
        res = ab["result"]
        row["pa"] += 1
        if res not in ("四球", "死球", "犠打", "犠飛"):
            row["ab"] += 1
        if res in HIT_RESULTS:
            row["h"] += 1
        if res == "二塁打":
            row["double"] += 1
        elif res == "三塁打":
            row["triple"] += 1
        elif res == "本塁打":
            row["hr"] += 1
        elif res == "四球":
            row["bb"] += 1
        elif res == "死球":
            row["hbp"] += 1
        elif res == "三振":
            row["so"] += 1
        elif res == "犠打":
            row["sac"] += 1
        elif res == "犠飛":
            row["sf"] += 1
        elif res == "失策出塁":
            row["error_reach"] += 1
        elif res == "併殺打":
            row["gdp"] += 1

    # タリー(打点/得点/失策/盗塁/盗塁死)を反映
    for name, t in tally.items():
        if name in helpers:
            continue
        row = rows.get(name) or ensure(name, 0, "", "途中")
        row["rbi"] = int(t.get("rbi", 0))
        row["r"] = int(t.get("run", 0))
        row["e"] = int(t.get("error", 0))
        row["sb"] = int(t.get("sb", 0))
        row["cs"] = int(t.get("cs", 0))

    return list(rows.values())


PITCHING_ZERO_FIELDS = ("pitches", "r", "er", "h", "hr", "so", "bb", "hbp", "bk", "wp")


def _starting_pitcher(sub: dict) -> str:
    for lr in sub["lineup"]:
        if lr.get("position") in ("投手", "投"):
            return lr["name"]
    return ""


def pitcher_by_inning(sub: dict) -> dict:
    """各イニング(自チーム守備)の投手名。交代は substitutions の
    'type=def' かつ「新しい守備位置が投手」のものから拾う。"""
    max_inning = max((d["inning"] for d in sub["defense"]), default=0)
    fs_inning = (sub.get("finalState") or {}).get("inning")
    if isinstance(fs_inning, int):
        max_inning = max(max_inning, fs_inning)
    cur = _starting_pitcher(sub)
    result: dict[int, str] = {}
    # from の回数をパース: '3回表' / '3回' -> 3
    changes = []
    for s in sub.get("substitutions", []):
        if s.get("type") != "def":
            continue
        detail = s.get("detail", "")
        # detail 形式: "<名前> 守備 <旧位置> → <新位置>"。新位置が投手のときだけ投手交代
        if detail.rsplit("→", 1)[-1].strip() != "投手":
            continue
        frm = s.get("from", "")
        digits = "".join(ch for ch in frm if ch.isdigit())
        if not digits:
            continue
        new_name = detail.split("守備")[0].strip()
        changes.append((int(digits), new_name))
    changes.sort()
    ci = 0
    for inn in range(1, max_inning + 1):
        while ci < len(changes) and changes[ci][0] <= inn:
            cur = changes[ci][1]
            ci += 1
        result[inn] = cur
    return result


def _blank_pitching(game_id: str, name: str, roster: dict, order: int) -> dict:
    row = {
        "game_id": game_id, "number": roster.get(name, ""), "name": name,
        "is_roster_member": name in roster, "decision": "-",
        "innings": 0.0, "complete_game": False, "shutout": False, "order": order,
    }
    for f in PITCHING_ZERO_FIELDS:
        row[f] = 0
    return row


MANUAL_PITCH_FIELDS = ("r", "er", "h", "hr", "so", "bb", "hbp", "wp")


def pitching_logs_from_manual(sub: dict, roster: dict) -> list[dict]:
    """入力アプリの「投手成績」テーブル(紙のスコアシートと同じ、行=投手・列=集計値)から
    そのまま作る。投球回はアウト数(outs)を3で割って算出。自責点は与えられた値をそのまま使う
    (失点との区別はスコアラーの入力次第)。"""
    game_id = game_id_for(sub)
    rows = []
    for i, p in enumerate(sub.get("pitchers") or []):
        name = str(p.get("name") or "").strip()
        if not name:
            continue
        row = _blank_pitching(game_id, name, roster, int(p.get("order") or i + 1))
        row["innings"] = round(int(p.get("outs", 0) or 0) / 3, 4)
        for f in MANUAL_PITCH_FIELDS:
            row[f] = int(p.get(f, 0) or 0)
        dec = p.get("decision")
        if dec in PITCH_DECISIONS:
            row["decision"] = dec
        row["pitches"] = max(0, int(p.get("pitches", 0) or 0))
        rows.append(row)
    return rows


def pitching_logs_from_submission(sub: dict, roster: dict) -> list[dict]:
    helpers = helper_names(sub)
    return [r for r in _pitching_logs_from_submission(sub, roster) if r["name"] not in helpers]


def _pitching_logs_from_submission(sub: dict, roster: dict) -> list[dict]:
    game_id = game_id_for(sub)
    manual = pitching_logs_from_manual(sub, roster)
    if manual:
        return manual

    # フォールバック: 投手テーブル未入力の古い送信データは守備ログのイニングから推測
    pbi = pitcher_by_inning(sub)
    if not any(pbi.values()):
        print(f"[warn] {game_id}: 投手が特定できないため pitching_logs を出力しません", file=sys.stderr)
        return []

    rows: dict[str, dict] = {}
    order_seq: list[str] = []
    outs: dict[str, int] = {}

    for dp in sub["defense"]:
        pitcher = pbi.get(dp["inning"], "")
        if not pitcher:
            continue
        if pitcher not in rows:
            order_seq.append(pitcher)
            rows[pitcher] = _blank_pitching(game_id, pitcher, roster, len(order_seq))
            outs[pitcher] = 0
        row = rows[pitcher]
        res = dp["result"]
        if res in ("アウト", "三振"):
            outs[pitcher] += 1
        elif res == "併殺":
            outs[pitcher] += 2
        if res == "三振":
            row["so"] += 1
        elif res == "安打":
            row["h"] += 1
        elif res == "四球":
            row["bb"] += 1
        elif res == "死球":
            row["hbp"] += 1
        runs = int(dp.get("runsAllowed", 0) or 0)
        row["r"] += runs
        row["er"] += runs  # 自責/非自責は入力アプリに無いので同値

    for name, row in rows.items():
        row["innings"] = round(outs[name] / 3, 4)

    return list(rows.values())


ROSTER_TEXT_FIELDS = ("number", "position", "sub_position", "role_and_join_year", "career", "pr")


def load_roster(dirpath: str) -> dict | None:
    """submitted-games/0000-00-00_roster.json(入力アプリの「選手名簿」)を読む。無い・壊れていれば None。"""
    path = Path(dirpath) / f"{ROSTER_STEM}.json"
    if not path.exists():
        return None
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, ValueError) as e:
        print(f"[skip] {path.name}: {e}", file=sys.stderr)
        return None
    if not isinstance(obj, dict) or not isinstance(obj.get("players"), list):
        print(f"[skip] {path.name}: players が list でない", file=sys.stderr)
        return None
    return obj


def _main_info(position: str, throws: str, bats: str, age: str, prev: str) -> str:
    # スタッフは teams.one 由来の「コーチ」「マネージャー」等の肩書きを残す
    head = position
    if position.startswith("スタッフ"):
        head = (prev.split(" / ")[0] if prev else "") or "スタッフ"
    parts = [head]
    if throws or bats:
        parts.append(f"{throws}{bats}")
    if age:
        parts.append(f"{age}歳")
    return " / ".join(p for p in parts if p)


def apply_roster(out: dict, roster: dict | None) -> None:
    """名簿の追加・編集・退団を players に反映する(冪等)。
    既存選手は key(=元の名前)で突き合わせ、名前は変えない(成績の紐付けが名前なので)。"""
    if not roster:
        return
    players = out.setdefault("players", [])
    by_name = {p["name"]: p for p in players}
    for e in roster.get("players", []):
        if not isinstance(e, dict):
            continue
        name = str(e.get("name") or "").strip()
        key = str(e.get("key") or name).strip()
        p = by_name.get(key) or by_name.get(name)
        if p is None:
            if not name:
                continue
            p = {"number": "", "name": name, "main_info": "", "position": "", "sub_position": "",
                 "throw_bat": "", "role_and_join_year": "", "career": "-", "pr": "-"}
            players.append(p)
            by_name[name] = p
        for f in ROSTER_TEXT_FIELDS:
            if e.get(f) is not None:
                v = str(e[f]).strip()
                p[f] = v if (v or f not in ("career", "pr")) else "-"
        throws = str(e.get("throws") or "").strip()
        bats = str(e.get("bats") or "").strip()
        if throws in ("右", "左") and bats in ("右", "左", "両"):
            p["throw_bat"] = f"{throws}投 / {bats}打"
        else:
            throws = bats = ""
        age = str(e.get("age") or "").strip()
        if not age:
            m = re.search(r"(\d+)歳", p.get("main_info", ""))
            age = m.group(1) if m else ""
        if not throws:
            tb = p.get("throw_bat", "")
            throws = "左" if "左投" in tb else ("右" if "右投" in tb else "")
            bats = "両" if "両打" in tb else ("左" if "左打" in tb else ("右" if "右打" in tb else ""))
        p["main_info"] = _main_info(p.get("position", ""), throws, bats, age, p.get("main_info", ""))
        p["active"] = e.get("active", True) is not False


def rename_map(roster: dict | None) -> dict:
    """名簿で登録名を変えた選手の 旧名 -> 新名。key(=元の名前)と former_names(変更前の名前)の両方を見る。"""
    m: dict = {}
    for e in (roster or {}).get("players", []):
        if not isinstance(e, dict):
            continue
        name = str(e.get("name") or "").strip()
        if not name:
            continue
        olds = [str(x).strip() for x in (e.get("former_names") or []) if str(x).strip()]
        key = str(e.get("key") or "").strip()
        if key and not key.startswith("new_"):
            olds.append(key)
        for o in olds:
            if o and o != name:
                m[o] = name
    return m


def apply_renames(out: dict, m: dict) -> None:
    """登録名の変更を、選手名鑑・打撃/投手の記録・打球データ(detail_2026)に反映する(冪等)。"""
    if not m:
        return
    # 名鑑: 新しい名前の行がすでにあれば旧名の行は消す。無ければ旧名の行を新しい名前に
    names = {p["name"] for p in out.get("players", [])}
    kept = []
    for p in out.get("players", []):
        new = m.get(p["name"])
        if new:
            if new in names:
                continue
            p["name"] = new
            names.add(new)
        kept.append(p)
    out["players"] = kept
    for key in ("batting_logs", "pitching_logs"):
        for r in out.get(key, []):
            if r.get("name") in m:
                r["name"] = m[r["name"]]
    d26 = out.get("detail_2026") or {}
    for old, new in m.items():
        if old not in d26:
            continue
        src = d26.pop(old)
        if new not in d26:
            d26[new] = src
            continue
        dst = d26[new]
        sb = (src.get("batting") or {}).get("batted_balls") or []
        dst.setdefault("batting", {}).setdefault("batted_balls", []).extend(sb)


def rename_submission(sub: dict, m: dict) -> dict:
    """登録名を変える前に記録した試合も、新しい名前で集計できるように名前を付け替えた複製を返す。"""
    if not m:
        return sub
    import copy as _copy
    s = _copy.deepcopy(sub)
    f = lambda n: m.get(n, n)  # noqa: E731
    for r in s.get("lineup", []):
        if isinstance(r, dict) and "name" in r:
            r["name"] = f(r["name"])
    for ab in s.get("atBats", []):
        if ab.get("batter"):
            ab["batter"] = f(ab["batter"])
    for p in s.get("pitchers") or []:
        if p.get("name"):
            p["name"] = f(p["name"])
    for d in s.get("defense", []):
        if d.get("fielder"):
            d["fielder"] = f(d["fielder"])
    if isinstance(s.get("playerTally"), dict):
        s["playerTally"] = {f(k): v for k, v in s["playerTally"].items()}
    for sb in s.get("substitutions", []):
        if isinstance(sb.get("detail"), str):
            for o, n in m.items():
                sb["detail"] = sb["detail"].replace(o, n)
    return s


def merge(base: dict, submissions: list[dict], roster_file: dict | None = None) -> dict:
    import copy as _copy
    out = _copy.deepcopy(base)
    renames = rename_map(roster_file)
    apply_renames(out, renames)
    apply_roster(out, roster_file)
    roster = roster_index(out)
    bats = roster_bats(out)

    # 既存の sub_ 由来の行を全部除去してから入れ直す = 冪等。
    # ファイルを消したら試合も消える(--out がベースを指していても)。
    out["games"] = [g for g in out["games"] if not str(g["game_id"]).startswith("sub_")]
    out["batting_logs"] = [b for b in out["batting_logs"] if not str(b["game_id"]).startswith("sub_")]
    out["pitching_logs"] = [p for p in out["pitching_logs"] if not str(p["game_id"]).startswith("sub_")]

    # detail_2026 の中の「アプリ由来(src=app)」打球を除去してから入れ直す = 冪等
    d26 = out.setdefault("detail_2026", {})
    for det in d26.values():
        bb = (det.get("batting") or {}).get("batted_balls")
        if isinstance(bb, list):
            det["batting"]["batted_balls"] = [
                x for x in bb if not (isinstance(x, dict) and x.get("src") == "app")
            ]

    seen: set[str] = set()
    for s in (rename_submission(x, renames) for x in submissions):
        gid = game_id_for(s)
        if gid in seen:
            print(f"[skip] {gid}: 同じ game_id の試合が複数あります", file=sys.stderr)
            continue
        try:
            game_entry = game_entry_from_submission(s)
            batting_logs = batting_logs_from_submission(s, roster)
            pitching_logs = pitching_logs_from_submission(s, roster)
            balls_by_name = batted_balls_from_submission(s, bats)
        except Exception as e:  # noqa: BLE001 - 1試合の変換失敗で他を巻き込まない
            print(f"[skip] {gid}: {e}", file=sys.stderr)
            continue
        out["games"].append(game_entry)
        out["batting_logs"].extend(batting_logs)
        out["pitching_logs"].extend(pitching_logs)
        # 2026年の試合なら detail_2026(スプレーチャート)にも打球を足す
        if s["game"]["date"].startswith("2026-"):
            for name, balls in balls_by_name.items():
                det = d26.setdefault(name, {"batting": {
                    "batted_balls": [], "risp": {"pa": 0, "h": 0}, "two_strike": {"pa": 0, "h": 0}}})
                det.setdefault("batting", {}).setdefault("batted_balls", [])
                det["batting"]["batted_balls"].extend(balls)
        seen.add(gid)

    # 同一日付の試合は元の並び順を保つ(ベースが日付ソート済みとは限らない)
    for i, g in enumerate(out["games"]):
        g["__ord"] = i
    out["games"].sort(key=lambda g: (g.get("date_sort", ""), g["__ord"]))
    for g in out["games"]:
        del g["__ord"]
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="submitted-games を dataset にマージ")
    ap.add_argument("--base", required=True)
    ap.add_argument("--submitted", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    base = json.loads(Path(args.base).read_text(encoding="utf-8"))
    base_game_count = len(base["games"])
    submissions = load_submitted(args.submitted)
    merged = merge(base, submissions, load_roster(args.submitted))

    # 安全策: 出力を検証してから移動
    text = json.dumps(merged, ensure_ascii=False, separators=(",", ":"))
    reparsed = json.loads(text)  # parse できなければ例外で落ちる(= 本ファイルは無傷)
    if len(reparsed["games"]) < base_game_count:
        print("[abort] マージ結果の games がベースより減っている。中断します。", file=sys.stderr)
        return 1
    for key in ("games", "batting_logs", "pitching_logs", "players"):
        if not isinstance(reparsed.get(key), list):
            print(f"[abort] {key} が list でない。中断します。", file=sys.stderr)
            return 1
    if "detail_2026" in reparsed and not isinstance(reparsed["detail_2026"], dict):
        print("[abort] detail_2026 が object でない。中断します。", file=sys.stderr)
        return 1

    out_path = Path(args.out)
    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(out_path)
    print(f"[ok] {len(submissions)} 試合をマージ → {out_path} "
          f"(games {base_game_count} → {len(reparsed['games'])})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
