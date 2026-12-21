"""Regression tests for nightly stale-warning cleanup."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts.cleanup import record_in_force, remove_stale_no_expiry
from scripts import regenerate


@pytest.mark.parametrize(
    "payload",
    [
        [],
        None,
        "snapshot",
        {"type": "FeatureCollection", "features": [None]},
        {"type": "FeatureCollection", "features": {}},
        {"type": "FeatureCollection", "features": "invalid"},
        {"type": "Feature", "properties": ["invalid"]},
        {"type": "Feature", "properties": None},
        {"type": "Feature", "properties": {"valid_from": 123}},
        {"type": "Feature", "properties": {"valid_from": "invalid"}},
    ],
)
def test_cleanup_skips_invalid_records_and_moves_stale_warning(
    tmp_path: Path,
    payload: object,
) -> None:
    current_dir = tmp_path / "current"
    history_dir = tmp_path / "history"
    current_dir.mkdir()
    invalid_path = current_dir / "invalid.json"
    original = json.dumps(payload)
    invalid_path.write_text(original, encoding="utf-8")
    stale_path = current_dir / "NAVAREA_XIX_1_20.json"
    stale_path.write_text(
        json.dumps(
            {
                "type": "Feature",
                "properties": {"valid_from": "2020-01-01T00:00:00Z"},
            }
        ),
        encoding="utf-8",
    )

    moved = remove_stale_no_expiry([current_dir], history_dir_base=history_dir)

    assert moved == [stale_path]
    assert invalid_path.read_text(encoding="utf-8") == original
    assert (history_dir / "2020" / "navwarns" / stale_path.name).exists()


def test_positive_evidence_protects_only_recently_confirmed_unexpired_ids(tmp_path, monkeypatch):
    now = datetime.now(timezone.utc)
    old = (now - timedelta(days=300)).isoformat()
    current = tmp_path / "current"
    nav = current / "navwarns"
    nav.mkdir(parents=True)
    monkeypatch.setattr(regenerate, "CURRENT_DIR", current)
    def warning(fid, **properties):
        return {"type": "Feature", "id": fid, "properties": {"valid_from": old, **properties}}

    group = warning("A 1/25#grp1", parent_id="A 1/25")
    expired = warning("A 2/25", valid_until=old)
    stale = warning("B 1/25")
    unlisted = warning("A 3/25")
    features = [group, expired, stale, unlisted]
    paths = []
    for i, f in enumerate(features):
        path = nav / f"W_{i}_25.json"
        path.write_text(json.dumps(f))
        paths.append(path)
    record_in_force(current, "A", ["A 1/25", "A 2/25", "A 3/25"], now)
    record_in_force(current, "A", ["A 1/25", "A 2/25"], now)
    record_in_force(current, "B", ["B 1/25"], now - timedelta(days=90))
    bulletin = warning("NAVAREA XX 4/26", body="NAVAREA XX WARNINGS IN FORCE:\n2025 SERIES: 1.",
                       dtg=now.isoformat())
    listed = warning("NAVAREA XX 1/25")
    for i, f in enumerate([listed, bulletin]):
        (nav / f"XX_{i}_25.json").write_text(json.dumps(f))
    features += [listed, bulletin]
    collection = regenerate._live_collection(features, now)
    assert collection["features"] == [group, listed]
    assert collection["confirmed_on"] == {
        "A 1/25": now.date().isoformat(), "NAVAREA XX 1/25": now.date().isoformat()
    }
    moved = remove_stale_no_expiry([nav], history_dir_base=tmp_path / "history")
    assert moved == [*paths[2:], nav / "XX_1_25.json"]
    assert group["properties"]["valid_from"] == old


def test_dated_prip_roster_is_not_the_entire_page(tmp_path, monkeypatch):
    from scripts import scraper_prips
    monkeypatch.setattr(scraper_prips, "CURRENT_DIR", tmp_path)
    scraper_prips.record_roster("""
        <b>ДЕЙСТВУЮЩИЕ ПРИП ЗАПАД НА 290000 НОЯБРЬ 2026 ГОДА</b>
        <pre>2022 ГОД 16 96
        2026 ГОД 1, 21,
        30=
        CANCEL 18/26</pre><span>ПРИП ЗАПАД 44/26</span>""".encode())
    record = json.loads((tmp_path / ".in_force_PRIP_WEST").read_bytes())
    assert record["observed"] == "2026-11-29T00:00:00+00:00"
    assert set(record["ids"]) == {"PRIP WEST 16/22", "PRIP WEST 96/22", "PRIP WEST 1/26",
                                  "PRIP WEST 21/26", "PRIP WEST 30/26"}
