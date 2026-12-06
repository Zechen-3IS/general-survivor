"""球员世界排名解析：manifest 按 qiuCode 优先带 rank 的行。"""

from __future__ import annotations

from app.domain.players import (
    _indexes,
    _manifest,
    enrich_player,
    player_world_rank,
)


def test_qiu_id_resolves_world_rank():
    assert player_world_rank("qiu-S0AG", "辛纳") >= 1
    assert player_world_rank("qiu-Z355", "亚-兹韦列夫") >= 3


def test_enrich_player_fills_missing_rank():
    row = enrich_player("qiu-S0AG", "辛纳", 0)
    assert row["rank"] >= 1


def test_indexes_prefer_ranked_duplicate():
    by_code, _ = _indexes()
    meta = by_code.get("S0AG") or by_code.get("qiu-S0AG") or {}
    assert int(meta.get("rank") or 0) >= 1
    rows = [
        v
        for v in _manifest().values()
        if str(v.get("qiuCode") or "") == "S0AG"
    ]
    assert rows
    assert any(int(v.get("rank") or 0) >= 1 for v in rows)
