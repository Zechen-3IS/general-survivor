"""丘网横签表解析：单打/双打对阵、比分、晋级关系。

数据源：https://www.live-tennis.cn/zh/draw/ajax/{drawId}/{year}/device/pc/horizontal/true
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import date
from html import unescape
from typing import Dict, List, Optional, Sequence, Tuple

from app.crawl.live_tennis_pap import _get_text

ROUND_ORDER = ["R128", "R64", "R32", "R16", "QF", "SF", "F"]
QUAL_ROUND_ORDER = ["Q1", "Q2", "Q3", "Q4"]
# 展示/排序：资格赛在正赛前
ALL_ROUND_ORDER = QUAL_ROUND_ORDER + ROUND_ORDER

SECTION_FOR_TOUR = {
    "ATP": "MS",
    "WTA": "WS",
}
QUAL_SECTION_FOR_TOUR = {
    "ATP": "QS",
    "WTA": "PS",
}
DOUBLES_SECTION_FOR_TOUR = {
    "ATP": "MD",
    "WTA": "WD",
}


def make_qiu_team_id(player_id_1: str, player_id_2: str = "") -> str:
    ids = sorted(x for x in [(player_id_1 or "").strip(), (player_id_2 or "").strip()] if x)
    if not ids:
        return ""
    if len(ids) == 1:
        return ids[0]
    return f"{ids[0]}+{ids[1]}"


@dataclass
class QiuMatch:
    """丘网签表一场（单打或双打）。"""

    competition_id: str
    round_abbr: str
    player_a_id: str
    player_a_name: str
    player_a_name_en: str
    player_b_id: str
    player_b_name: str
    player_b_name_en: str
    winner_player_id: Optional[str]
    score_text: str
    status: str  # finished | in_progress | scheduled
    slot: int
    section: str  # MS | WS | MD | WD | …
    draw_id: str
    match_date: Optional[date] = None
    is_qualifying: bool = False
    court: str = ""
    round_desc: str = ""
    start_at_unix: Optional[int] = None
    discipline: str = "singles"  # singles | doubles
    player_a2_id: str = ""
    player_a2_name: str = ""
    player_a2_name_en: str = ""
    player_b2_id: str = ""
    player_b2_name: str = ""
    player_b2_name_en: str = ""
    team_a_id: str = ""
    team_b_id: str = ""
    winner_team_id: Optional[str] = None


_FAKE_PLAYER_NAMES = frozenset(
    {
        "即将开始",
        "进行中",
        "已结束",
        "未开始",
        "未开赛",
        "完赛",
        "live",
        "scheduled",
        "finished",
    }
)
_SCHEDULE_CELL = re.compile(r"^(\d{10})\s+(.+)$")
_COMPACT_SET = re.compile(r"^(\d)(\d)(?:\((\d+)\))?$")
_DASH_SET = re.compile(r"^\d{1,2}[-–]\d{1,2}(?:\(\d+\))?$")


def is_placeholder_name(name: str) -> bool:
    n = (name or "").strip()
    return n in _FAKE_PLAYER_NAMES or n.lower() in _FAKE_PLAYER_NAMES


def classify_score_cell(raw: str) -> dict:
    """区分网球比分 / 开赛时间戳+场地 / 空。"""
    text = unescape(raw or "")
    text = text.replace("\xa0", " ").replace("&nbsp;", " ")
    text = re.sub(r"\s+", " ", text).strip()
    empty = {"kind": "empty", "score": "", "court": "", "unix": None}
    if not text:
        return empty
    m = _SCHEDULE_CELL.match(text)
    if m:
        unix = int(m.group(1))
        if 1_600_000_000 <= unix <= 2_200_000_000:
            return {
                "kind": "schedule",
                "score": "",
                "court": (m.group(2) or "").strip()[:64],
                "unix": unix,
            }
    tokens = text.split()
    if tokens and all(_COMPACT_SET.match(t) or _DASH_SET.match(t) for t in tokens):
        return {"kind": "score", "score": text, "court": "", "unix": None}
    if re.search(r"\d[-–]\d", text) or (
        re.fullmatch(r"[\d\s()\-–]+", text) and not (text.isdigit() and len(text) == 10)
    ):
        return {"kind": "score", "score": text, "court": "", "unix": None}
    return {"kind": "note", "score": "", "court": text[:64], "unix": None}


def format_qiu_score(raw: str) -> str:
    """把丘网压缩比分 62 / 76(4) 转成 6-2 / 7-6(4)。"""
    if not raw:
        return ""
    parts = []
    for p in (raw or "").split():
        m = _COMPACT_SET.fullmatch(p)
        if m:
            s = f"{m.group(1)}-{m.group(2)}"
            if m.group(3):
                s += f"({m.group(3)})"
            parts.append(s)
        else:
            parts.append(p)
    return " ".join(parts)


def resolve_live_status(
    *,
    winner_id: Optional[str],
    tennis_score: str,
    start_unix: Optional[int],
    now_ts: Optional[float] = None,
) -> str:
    if winner_id:
        return "finished"
    if tennis_score:
        return "in_progress"
    now = int(now_ts if now_ts is not None else time.time())
    if start_unix and now >= int(start_unix):
        return "in_progress"
    return "scheduled"


def _strip_entry_sign(zh: str) -> str:
    text = re.sub(r"<[^>]+>", "", zh or "")
    text = unescape(text).strip()
    # /W /Q /WC、种子号等签表前缀
    text = re.sub(
        r"^[\/（(]*\s*(?:LL|WC|SE|PR|NG|Q|W|P)\d*\s*[\/)）]*\s*",
        "",
        text,
        flags=re.I,
    )
    text = re.sub(r"^\d+\s*", "", text)
    return text.strip()


def _parse_pname_match(m: re.Match) -> Optional[dict]:
    en = unescape((m.group(2) or "").strip())
    zh = _strip_entry_sign(m.group(3))
    if not en and not zh:
        return None
    if en.lower() == "bye" or zh in ("轮空", "BYE"):
        return None
    pid = (m.group(1) or "").strip() or en
    if is_placeholder_name(zh) or is_placeholder_name(en):
        return None
    return {
        "id": f"qiu-{pid}",
        "raw_id": pid,
        "en": en,
        "zh": zh or en,
    }


def _parse_pname(cell: str) -> Optional[dict]:
    m = re.search(
        r'<pname data-id="([^"]*)" alt="([^"]*)">([\s\S]*?)</pname>',
        cell,
        flags=re.I,
    )
    if not m:
        return None
    return _parse_pname_match(m)


def _parse_side(cell: str) -> List[dict]:
    """一格内全部球员（单打 1 人，双打同格 2 人）。"""
    out: List[dict] = []
    seen = set()
    for m in re.finditer(
        r'<pname data-id="([^"]*)" alt="([^"]*)">([\s\S]*?)</pname>',
        cell or "",
        flags=re.I,
    ):
        p = _parse_pname_match(m)
        if not p or p["id"] in seen:
            continue
        seen.add(p["id"])
        out.append(p)
    return out


def _side_key(side: Optional[Sequence[dict]]) -> Tuple[str, ...]:
    if not side:
        return tuple()
    return tuple(sorted(p["id"] for p in side if p and p.get("id")))


def _parse_block_rows(block_html: str) -> List[List[dict]]:
    rows: List[List[dict]] = []
    for tr in re.findall(r"<tr>([\s\S]*?)</tr>", block_html):
        cells: List[dict] = []
        for attrs, inner in re.findall(r"<td([^>]*)>([\s\S]*?)</td>", tr):
            cls_m = re.search(r'class="([^"]*)"', attrs)
            cls = cls_m.group(1) if cls_m else ""
            if "cDrawSeq" in cls:
                continue
            score = ""
            if "cDrawGridScore" in cls:
                score = re.sub(r"<[^>]+>", "", inner).strip()
            side = _parse_side(inner)
            cells.append(
                {
                    "side": side,
                    # 兼容旧字段：取首人
                    "player": side[0] if side else None,
                    "score": score,
                }
            )
        if cells:
            rows.append(cells)
    return rows


def _infer_round_labels(n_first_round_matches: int) -> List[str]:
    mapping = {64: 0, 32: 1, 16: 2, 8: 3, 4: 4, 2: 5, 1: 6}
    start = mapping.get(n_first_round_matches)
    if start is None:
        for n, idx in sorted(mapping.items(), reverse=True):
            if n_first_round_matches >= n:
                start = idx
                break
    if start is None:
        start = 2
    return ROUND_ORDER[start:]


def _matches_from_rows(
    rows: List[List[dict]],
    round_labels: Sequence[str],
    *,
    slot_base: int,
) -> List[dict]:
    if not rows:
        return []
    ncols = max(len(r) for r in rows)
    out: List[dict] = []
    for c in range(max(0, ncols - 1)):
        if c >= len(round_labels):
            break
        label = round_labels[c]
        span = 2 ** (c + 1)
        for start in range(0, len(rows), span):
            chunk = rows[start : start + span]
            if len(chunk) < span:
                break
            sides: List[List[dict]] = []
            seen = set()
            score = ""
            next_sides: List[List[dict]] = []
            for row in chunk:
                if c < len(row) and row[c].get("side"):
                    side = row[c]["side"]
                    key = _side_key(side)
                    if key and key not in seen:
                        seen.add(key)
                        sides.append(list(side))
                if c + 1 < len(row):
                    if row[c + 1]["score"]:
                        score = row[c + 1]["score"]
                    if row[c + 1].get("side"):
                        next_sides.append(list(row[c + 1]["side"]))
            if not sides:
                continue
            sa = sides[0]
            sb = sides[1] if len(sides) > 1 else None
            winner_side = None
            keys = {_side_key(sa), _side_key(sb) if sb else None}
            for ns in next_sides:
                if _side_key(ns) in keys:
                    winner_side = ns
                    break
            if winner_side is None and len(sides) == 1 and next_sides:
                # 轮空晋级
                winner_side = sa
            meta = classify_score_cell(score)
            out.append(
                {
                    "round": label,
                    "slot": slot_base + start,
                    "a": sa,
                    "b": sb,
                    "score": meta["score"],
                    "court": meta["court"],
                    "start_at_unix": meta["unix"],
                    "winner": winner_side,
                }
            )
    return out


def _split_section_bodies(html: str, section: str) -> List[str]:
    marks = list(
        re.finditer(r'<div class="cDrawPart[^"]*" data-id="([^"]+)"[^>]*>', html)
    )
    bodies: List[str] = []
    for i, m in enumerate(marks):
        if m.group(1) != section:
            continue
        end = marks[i + 1].start() if i + 1 < len(marks) else len(html)
        bodies.append(html[m.end() : end])
    return bodies


def _normalize_side(side) -> List[dict]:
    """兼容旧结构（单 dict）与双打 side list。"""
    if not side:
        return []
    if isinstance(side, dict):
        return [side]
    return [p for p in side if p]


def _side_dedupe_key(m: dict) -> Tuple[str, Tuple[str, ...]]:
    ids = []
    for side in (_normalize_side(m.get("a")), _normalize_side(m.get("b"))):
        ids.extend(p["id"] for p in side if p.get("id"))
    return (m["round"], tuple(sorted(ids)))


def _build_qiu_match(
    m: dict,
    *,
    draw_id: str,
    section: str,
    discipline: str,
) -> Optional[QiuMatch]:
    sa = _normalize_side(m.get("a"))
    sb = _normalize_side(m.get("b"))
    if not sa:
        return None
    pa, pa2 = sa[0], (sa[1] if len(sa) > 1 else None)
    bye = False
    if not sb:
        pb = {
            "id": f"qiu-bye-{m['round']}-{m['slot']}",
            "en": "BYE",
            "zh": "轮空",
        }
        pb2 = None
        bye = True
    else:
        pb, pb2 = sb[0], (sb[1] if len(sb) > 1 else None)
        bye = (pb.get("zh") or "") in ("轮空", "BYE")

    winner_side = _normalize_side(m.get("winner"))
    team_a = make_qiu_team_id(pa["id"], pa2["id"] if pa2 else "")
    team_b = make_qiu_team_id(pb["id"], pb2["id"] if pb2 else "")
    winner_team = make_qiu_team_id(
        winner_side[0]["id"],
        winner_side[1]["id"] if len(winner_side) > 1 else "",
    ) if winner_side else None
    if winner_team and winner_team not in (team_a, team_b):
        winner_team = None
    wid = winner_side[0]["id"] if winner_side else None
    if wid and wid not in (pa["id"], pb["id"], (pa2 or {}).get("id"), (pb2 or {}).get("id")):
        wid = None

    tennis = (m.get("score") or "").strip()
    court = (m.get("court") or "").strip()
    start_unix = m.get("start_at_unix")
    if bye and not winner_team:
        winner_team = team_a
        wid = pa["id"]
    status = (
        "finished"
        if bye
        else resolve_live_status(
            winner_id=wid or winner_team,
            tennis_score=tennis,
            start_unix=start_unix,
        )
    )
    cid = f"{draw_id}-{section}-{m['round']}-{m['slot']}"
    return QiuMatch(
        competition_id=cid,
        round_abbr=m["round"],
        player_a_id=pa["id"],
        player_a_name=pa["zh"],
        player_a_name_en=pa["en"],
        player_b_id=pb["id"],
        player_b_name=pb["zh"],
        player_b_name_en=pb["en"],
        winner_player_id=wid if status == "finished" else None,
        score_text=format_qiu_score(tennis),
        status=status,
        slot=int(m.get("slot") or 0),
        section=section,
        draw_id=draw_id,
        round_desc=m["round"],
        court=court,
        start_at_unix=int(start_unix) if start_unix else None,
        discipline=discipline,
        player_a2_id=(pa2 or {}).get("id") or "",
        player_a2_name=(pa2 or {}).get("zh") or "",
        player_a2_name_en=(pa2 or {}).get("en") or "",
        player_b2_id=(pb2 or {}).get("id") or "",
        player_b2_name=(pb2 or {}).get("zh") or "",
        player_b2_name_en=(pb2 or {}).get("en") or "",
        team_a_id=team_a if discipline == "doubles" else "",
        team_b_id=team_b if discipline == "doubles" else "",
        winner_team_id=(winner_team if status == "finished" and discipline == "doubles" else None),
    )


def parse_draw_section_matches(
    html: str,
    *,
    draw_id: str,
    section: str,
    discipline: str = "singles",
) -> List[QiuMatch]:
    """从签表 HTML 解析指定分区场次（MS/WS/MD/WD…）。"""
    section = (section or "MS").upper()
    disc = (discipline or "singles").lower()
    raw_rows: List[dict] = []
    for pi, body in enumerate(_split_section_bodies(html, section)):
        blocks = re.findall(
            r'<table class="cDrawBlock cDrawBlockLeft[^"]*">([\s\S]*?)</table>',
            body,
        )
        if not blocks:
            continue
        parsed_blocks = [_parse_block_rows(bh) for bh in blocks]
        n_r1 = sum(len(rows) // 2 for rows in parsed_blocks)
        if n_r1 <= 0:
            continue
        labels = _infer_round_labels(n_r1)
        for bi, rows in enumerate(parsed_blocks):
            slot_base = pi * 100_000 + bi * 1_000
            raw_rows.extend(
                _matches_from_rows(rows, labels, slot_base=slot_base)
            )

    best: Dict[Tuple[str, Tuple[str, ...]], dict] = {}
    for m in raw_rows:
        key = _side_dedupe_key(m)
        prev = best.get(key)
        if prev is None:
            best[key] = m
            continue
        merged = dict(prev)
        if m.get("score"):
            merged["score"] = m["score"]
        if m.get("court"):
            merged["court"] = m["court"]
        if m.get("start_at_unix"):
            merged["start_at_unix"] = m["start_at_unix"]
        if m.get("winner"):
            merged["winner"] = m["winner"]
        if m.get("a"):
            merged["a"] = m["a"]
        if m.get("b"):
            merged["b"] = m["b"]
        if int(m.get("slot") or 0) < int(prev.get("slot") or 10**9):
            merged["slot"] = m["slot"]
        best[key] = merged

    out: List[QiuMatch] = []
    for m in best.values():
        row = _build_qiu_match(m, draw_id=draw_id, section=section, discipline=disc)
        if row:
            out.append(row)

    out.sort(
        key=lambda x: (
            ROUND_ORDER.index(x.round_abbr)
            if x.round_abbr in ROUND_ORDER
            else 99,
            x.slot,
        )
    )
    return out


def parse_singles_matches(
    html: str,
    *,
    draw_id: str,
    section: str,
) -> List[QiuMatch]:
    """从签表 HTML 解析指定分区（MS/WS）全部单打场次。"""
    return parse_draw_section_matches(
        html, draw_id=draw_id, section=section, discipline="singles"
    )


def parse_doubles_matches(
    html: str,
    *,
    draw_id: str,
    section: str,
) -> List[QiuMatch]:
    """从签表 HTML 解析指定分区（MD/WD）全部双打场次。"""
    return parse_draw_section_matches(
        html, draw_id=draw_id, section=section, discipline="doubles"
    )


def _remap_qualifying_rounds(matches: List[QiuMatch]) -> List[QiuMatch]:
    """把资格赛签表里的 R128/R16… 改成 Q1/Q2/Q3（按实际轮次深度）。"""
    if not matches:
        return matches
    present = sorted(
        {(m.round_abbr or "").upper() for m in matches},
        key=lambda r: ROUND_ORDER.index(r) if r in ROUND_ORDER else 99,
    )
    # 已是 Q* 则保持
    if all(r.startswith("Q") for r in present):
        for m in matches:
            m.is_qualifying = True
        return matches
    mapping = {old: f"Q{i + 1}" for i, old in enumerate(present)}
    for m in matches:
        new_r = mapping.get((m.round_abbr or "").upper(), m.round_abbr)
        m.round_abbr = new_r
        m.round_desc = new_r
        m.is_qualifying = True
        m.competition_id = f"{m.draw_id}-{m.section}-{new_r}-{m.slot}"
    matches.sort(
        key=lambda x: (
            QUAL_ROUND_ORDER.index(x.round_abbr)
            if x.round_abbr in QUAL_ROUND_ORDER
            else 99,
            x.slot,
        )
    )
    return matches


def fetch_draw_html(draw_id: str, year: int) -> str:
    draw_id = str(draw_id).strip()
    year = int(year)
    url = (
        f"https://www.live-tennis.cn/zh/draw/ajax/{draw_id}/{year}"
        f"/device/pc/horizontal/true"
    )
    return _get_text(url, referer=f"https://www.live-tennis.cn/zh/draw/{draw_id}/{year}")


def fetch_singles_matches(
    draw_id: str,
    year: int,
    *,
    tour: str = "ATP",
    section: Optional[str] = None,
    include_qualifying: bool = True,
    html: Optional[str] = None,
) -> List[QiuMatch]:
    """拉取丘网签表并返回单打对阵（正赛 + 默认含资格赛）。"""
    tour_u = (tour or "ATP").upper()
    sec = (section or SECTION_FOR_TOUR.get(tour_u) or "MS").upper()
    page = html if html is not None else fetch_draw_html(draw_id, year)
    main = parse_singles_matches(page, draw_id=draw_id, section=sec)
    if not include_qualifying:
        return main
    qsec = QUAL_SECTION_FOR_TOUR.get(tour_u) or ("QS" if tour_u == "ATP" else "PS")
    try:
        quals = parse_singles_matches(page, draw_id=draw_id, section=qsec)
        quals = _remap_qualifying_rounds(quals)
        return list(quals) + list(main)
    except Exception:  # noqa: BLE001
        return main


def fetch_doubles_matches(
    draw_id: str,
    year: int,
    *,
    tour: str = "ATP",
    section: Optional[str] = None,
    html: Optional[str] = None,
) -> List[QiuMatch]:
    """拉取丘网签表并返回双打正赛对阵（男双 MD / 女双 WD）。"""
    tour_u = (tour or "ATP").upper()
    sec = (section or DOUBLES_SECTION_FOR_TOUR.get(tour_u) or "MD").upper()
    page = html if html is not None else fetch_draw_html(draw_id, year)
    return parse_doubles_matches(page, draw_id=draw_id, section=sec)


def section_for_tour(tour: str) -> str:
    return SECTION_FOR_TOUR.get((tour or "").upper(), "MS")


def doubles_section_for_tour(tour: str) -> str:
    return DOUBLES_SECTION_FOR_TOUR.get((tour or "").upper(), "MD")
