"""Tests for scripts/regenerate.py.

Covers the routing logic in regenerate_history that directs
PRIP files to regenerate_prip_file and navwarn files to
regenerate_navwarn_file, and verifies that PRIP files are
never subjected to the navwarn handler's deletion logic.
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import List
from unittest.mock import patch

import pytest

from scripts.regenerate import (
    rebuild_current_geojson,
    regenerate_all,
    regenerate_history,
    regenerate_navwarn_file,
    regenerate_prip_file,
)
from scripts import scraper_navareaxix_api as api
from scripts import scraper_prips
from scripts.scraper_andoya import OlexRoute, route_to_geojson_feature

# -- helpers -----------------------------------------------------------


def _minimal_prip_feature(msg_id: str = "PRIP ARKHANGELSK 1/25") -> dict:
    """Return a minimal valid PRIP GeoJSON Feature."""
    return {
        "type": "Feature",
        "id": msg_id,
        "geometry": {
            "type": "Point",
            "coordinates": [40.0, 65.0],
        },
        "properties": {
            "dtg": "2025-01-10T00:00:00",
            "raw_dtg": "ПРИП АРХАНГЕЛЬСК 1/25",
            "msg_id": msg_id,
            "year": 2025,
            "cancellations": [],
            "hazard_type": "hazardous operations",
            "geometry_kind": "point",
            "radius_nm": None,
            "body": "1. СТРЕЛЬБЫ\n2. ОТМ=",
            "cancel_date": None,
            "valid_from": None,
            "valid_until": None,
        },
    }


def _minimal_navwarn_feature(
    msg_id: str = "NAVAREA XX 1/25",
) -> dict:
    """Return a minimal valid navwarn GeoJSON Feature."""
    return {
        "type": "Feature",
        "id": msg_id,
        "geometry": {
            "type": "Point",
            "coordinates": [100.0, 70.0],
        },
        "properties": {
            "dtg": "2025-03-01T00:00:00",
            "raw_dtg": "010000 UTC MAR 25",
            "msg_id": msg_id,
            "year": 2025,
            "cancellations": [],
            "hazard_type": "hazardous operations",
            "geometry_kind": "point",
            "radius_nm": None,
            "body": "NAVAREA XX 1/25\nHAZARDOUS OPS",
            "cancel_date": None,
            "valid_from": None,
            "valid_until": None,
        },
    }


def test_prip_scrape_and_regeneration_use_same_json_format(tmp_path, monkeypatch):
    source = tmp_path / "source.html"
    source.write_text(
        '<div class="col-md-12"><span>ПРИП ЗАПАД 1/25</span>'
        '<pre>ПРИП ЗАПАД 1/25\n1. СТРЕЛЬБЫ\n2. ОТМ=</pre></div>',
        encoding="utf-8",
    )
    monkeypatch.setattr(scraper_prips, "CURRENT_DIR", tmp_path)
    scraper_prips.main([source])
    path, = (tmp_path / "prips").glob("*.json")

    def assert_format():
        raw = path.read_bytes()
        assert raw == (json.dumps(json.loads(raw), ensure_ascii=False, indent=2) + "\n").encode()

    assert_format()
    assert regenerate_prip_file(path, path.parent) == [path]
    assert_format()


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False))


@pytest.mark.parametrize("legacy", [False, True])
def test_regeneration_leaves_olex_features_intact(tmp_path, legacy):
    feature = route_to_geojson_feature(OlexRoute(
        area_name="DEFINE INNER",
        description_en="Danger area active during the launch window.",
        coordinates=[(69.35, 15.85), (69.28, 15.97), (69.30, 16.07)],
    ))
    if legacy:
        del feature["properties"]["source"]
    path = tmp_path / "ANDOYA_DEFINE_INNER.json"
    _write_json(path, feature)
    original = path.read_bytes()

    assert regenerate_navwarn_file(path, tmp_path) == []
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    ("source", "record"),
    [
        (api.NAVAREAXIX, {
            "warningnumber": "139/26", "eventid": 863536, "eventclass": "NA19",
            "status": "active", "dtg_timestamp": "2026-11-25T18:30:00",
            "updated_at": "2026-11-25T18:31:00",
            "message_en": (
                "NAVAREA XIX 139/26. Rocket launch.\n"
                "A. 69-00N 016-00E 69-10N 016-10E\n"
                "B. 70-00N 017-00E 70-10N 017-10E"
            ),
            "position": "MULTIPOLYGON(((16 69,17 69,17 70,16 69)))",
        }),
        (api.NAVCO, {
            "warningnumber": "339/2026", "eventid": 859314, "eventclass": "NAVCO",
            "status": "withdrawn", "dtg_timestamp": "2026-09-11T20:41:12",
            "updated_at": "2026-09-20T14:00:00",
            "message_en": "KUSUNDET LIGHT 63-00.18N 007-11.96E IS UNLIT.",
            "message_no": "Norsk tekst", "location": "Kusundet",
            "position": "POINT(7.199343 63.003002)",
        }),
    ],
)
def test_regeneration_preserves_api_geometry_and_metadata(tmp_path, source, record):
    original = api.record_to_feature(record, source)
    original["properties"]["custom_source_field"] = "preserve me"
    original["properties"]["corrections"] = [{"reason": "source correction"}]
    original["bbox"] = [0, 0, 1, 1]
    path = tmp_path / f"{api.safe_filename(original['id'])}.json"
    _write_json(path, original)

    written = regenerate_navwarn_file(path, tmp_path)

    assert written == [path]
    regenerated = json.loads(path.read_text(encoding="utf-8"))
    assert regenerated["geometry"] == original["geometry"]
    assert regenerated["bbox"] == original["bbox"]
    for key in (
        "eventid", "status", "eventclass", "updated_at", "source",
        "geometry_source", "geometry_kind", "radius_nm", "dtg",
        "valid_from", "valid_until", "custom_source_field", "corrections",
    ):
        assert regenerated["properties"][key] == original["properties"][key]
    if source is api.NAVCO:
        assert regenerated["properties"]["message_no"] == "Norsk tekst"
        assert regenerated["properties"]["location"] == "Kusundet"


def test_api_parsed_text_geometry_can_be_improved(tmp_path):
    record = {
        "warningnumber": "1/26",
        "eventid": 123,
        "status": "active",
        "dtg_timestamp": "2026-10-01T10:00:00",
        "position": "POINT EMPTY",
        "message_en": "Cable laying between positions: 60-5.40n 019-49.3e "
                      "60-1.89n 018-51.1e",
    }
    original = api.record_to_feature(record, api.NAVAREAXIX)
    original["geometry"] = None
    path = tmp_path / "NAVAREA_XIX_1_26.json"
    _write_json(path, original)

    regenerate_navwarn_file(path, tmp_path)

    result = json.loads(path.read_text(encoding="utf-8"))
    assert result["geometry"]["type"] == "LineString"
    assert result["properties"]["body"] == record["message_en"]
    assert result["properties"]["geometry_source"] == "parsed-text"
    assert result["properties"]["eventid"] == 123


def test_regeneration_corrects_matching_api_multipoint_area(tmp_path):
    record = {
        "warningnumber": "378/2026",
        "position": "MULTIPOINT((14.641667 69.181667),(15.371667 69.375),"
                    "(15.43 68.983333),(15.893333 69.236667))",
        "message_en": "DANGER AREA\nA. 69-10.97N 014-38.51E\n"
                      "B. 69-22.55N 015-22.36E\nC. 69-14.24N 015-53.60E\n"
                      "D. 68-59.02N 015-25.85E",
    }
    original = api.record_to_feature(record, api.NAVCO)
    original["geometry"] = api.wkt_to_geojson(record["position"])
    original["properties"]["geometry_source"] = "api-wkt"
    original["properties"]["geometry_kind"] = "multipoint"
    original["properties"].pop("source_geometry")
    path = tmp_path / "NAVCO_378_2026.json"
    _write_json(path, original)

    regenerate_navwarn_file(path, tmp_path)
    result = json.loads(path.read_text(encoding="utf-8"))
    assert result["geometry"]["type"] == "Polygon"
    assert result["properties"]["geometry_kind"] == "polygon"
    assert result["properties"]["geometry_source"] == "parsed-text"
    assert result["properties"]["source_geometry"] == original["geometry"]


def test_api_parsed_text_does_not_discard_previously_mapped_geometry(tmp_path, caplog):
    original = api.record_to_feature({
        "warningnumber": "1/26", "eventid": 123, "status": "active",
        "dtg_timestamp": "2026-10-01T10:00:00", "position": "POINT EMPTY",
        "message_en": "WARNING WITH NO COORDINATES",
    }, api.NAVAREAXIX)
    original["geometry"] = {"type": "Point", "coordinates": [15, 70]}
    path = tmp_path / "NAVAREA_XIX_1_26.json"
    _write_json(path, original)

    regenerate_navwarn_file(path, tmp_path)

    result = json.loads(path.read_text(encoding="utf-8"))
    assert result["geometry"] == original["geometry"]
    assert "Preserving existing geometry" in caplog.text


def test_prip_collapse_preserves_old_files_on_conflict_or_write_failure(tmp_path):
    base = _minimal_prip_feature()
    parent = base["id"]
    members = []
    for i in (1, 2):
        member = {**base, "id": f"{parent}#grp{i}", "properties": {
            **base["properties"], "parent_id": parent, "group_index": i}}
        path = tmp_path / f"PRIP_ARKHANGELSK_1_25_grp{i}.json"
        _write_json(path, member)
        members.append(path)
    original = {p: p.read_bytes() for p in members}
    target = tmp_path / "PRIP_ARKHANGELSK_1_25.json"
    _write_json(target, _minimal_prip_feature("PRIP WEST 1/25"))
    assert regenerate_prip_file(members[0], tmp_path) == []
    assert json.loads(target.read_text())["id"] == "PRIP WEST 1/25"
    target.unlink()
    with patch("scripts.regenerate._write_feature", side_effect=OSError("disk full")):
        with pytest.raises(OSError, match="disk full"):
            regenerate_prip_file(members[0], tmp_path)
    assert {p: p.read_bytes() for p in tmp_path.iterdir()} == original
    assert regenerate_prip_file(members[0], tmp_path) == [target]
    assert list(tmp_path.iterdir()) == [target]


# ------------------------------------------------------------------
# regenerate_history routing
# ------------------------------------------------------------------


class TestRegenerateHistoryRouting:
    """Verify PRIP vs navwarn routing in regenerate_history.

    Regression: before the fix, all history files were routed
    through regenerate_navwarn_file — including PRIPs.  The
    navwarn handler has deletion logic for expanding groups,
    which could destroy PRIP files that have no HTML source.
    """

    def test_prip_in_prips_dir_uses_prip_handler(
        self,
        tmp_path: Path,
    ) -> None:
        """PRIP file under history/<year>/prips/ -> prip handler."""
        prip_dir = tmp_path / "2025" / "prips"
        prip_path = prip_dir / "PRIP_ARKHANGELSK_1_25.json"
        _write_json(prip_path, _minimal_prip_feature())

        with (
            patch("scripts.regenerate.HISTORY_DIR", tmp_path),
            patch(
                "scripts.regenerate.regenerate_prip_file",
                return_value=[prip_path],
            ) as mock_prip,
            patch(
                "scripts.regenerate.regenerate_navwarn_file",
                return_value=[],
            ) as mock_nw,
        ):
            regenerate_history(dry_run=False)

        mock_prip.assert_called_once()
        mock_nw.assert_not_called()

    def test_shrinking_family_replaces_exactly_its_members(self, tmp_path, monkeypatch):
        from scripts import regenerate

        parent = "NAVAREA XIX 87/20"
        fixture_dir = Path(__file__).parents[1] / "history/2020/navwarns"
        original = json.loads(next(fixture_dir.glob("NAVAREA_XIX_87_20*.json")).read_text())
        directory = tmp_path / "2020" / "navwarns"
        for i in range(1, 33):
            feature = {**original, "id": f"{parent}#grp{i}",
                       "properties": {**original["properties"], "parent_id": parent, "group_index": i}}
            _write_json(directory / f"NAVAREA_XIX_87_20_grp{i}.json", feature)
        other = directory / "NAVAREA_XIX_87_20_grp33.json"
        _write_json(other, _minimal_navwarn_feature("NAVAREA XIX 870/20"))
        monkeypatch.setattr(regenerate, "HISTORY_DIR", tmp_path)
        before = {p: p.read_bytes() for p in directory.iterdir()}
        # Direct invocation must not treat a filename look-alike as a sibling.
        first = directory / "NAVAREA_XIX_87_20_grp1.json"
        regenerate_navwarn_file(first, directory, dry_run=True)
        assert before == {p: p.read_bytes() for p in directory.iterdir()}
        written = regenerate_navwarn_file(first, directory)
        assert len(written) == 5
        assert set(directory.iterdir()) == {*written, other}
        assert other.read_bytes() == before[other]
        # Use the walker's ordinary filename for the unrelated notice on replay.
        other.rename(directory / "NAVAREA_XIX_870_20.json")
        expected = {p: p.read_bytes() for p in written}
        assert regenerate_history()["history_processed"] == 2
        assert expected == {p: p.read_bytes() for p in written}

    def test_prip_prefix_in_navwarns_dir_uses_prip_handler(
        self,
        tmp_path: Path,
    ) -> None:
        """PRIP_ prefixed file under navwarns/ -> prip handler."""
        nw_dir = tmp_path / "2025" / "navwarns"
        prip_path = nw_dir / "PRIP_WEST_5_25.json"
        _write_json(prip_path, _minimal_prip_feature("PRIP WEST 5/25"))

        with (
            patch("scripts.regenerate.HISTORY_DIR", tmp_path),
            patch(
                "scripts.regenerate.regenerate_prip_file",
                return_value=[prip_path],
            ) as mock_prip,
            patch(
                "scripts.regenerate.regenerate_navwarn_file",
                return_value=[],
            ) as mock_nw,
        ):
            regenerate_history(dry_run=False)

        mock_prip.assert_called_once()
        mock_nw.assert_not_called()

    def test_navwarn_uses_navwarn_handler(
        self,
        tmp_path: Path,
    ) -> None:
        """Regular navwarn -> navwarn handler (not prip)."""
        nw_dir = tmp_path / "2025" / "navwarns"
        nw_path = nw_dir / "NAVAREA_XX_1_25.json"
        _write_json(nw_path, _minimal_navwarn_feature())

        with (
            patch("scripts.regenerate.HISTORY_DIR", tmp_path),
            patch(
                "scripts.regenerate.regenerate_prip_file",
                return_value=[],
            ) as mock_prip,
            patch(
                "scripts.regenerate.regenerate_navwarn_file",
                return_value=[nw_path],
            ) as mock_nw,
        ):
            regenerate_history(dry_run=False)

        mock_nw.assert_called_once()
        mock_prip.assert_not_called()

    def test_mixed_files_routed_correctly(
        self,
        tmp_path: Path,
    ) -> None:
        """Both PRIP and navwarn files: each to its handler."""
        prip_dir = tmp_path / "2025" / "prips"
        nw_dir = tmp_path / "2025" / "navwarns"
        prip_path = prip_dir / "PRIP_ARKHANGELSK_1_25.json"
        nw_path = nw_dir / "NAVAREA_XX_1_25.json"
        _write_json(prip_path, _minimal_prip_feature())
        _write_json(nw_path, _minimal_navwarn_feature())

        with (
            patch("scripts.regenerate.HISTORY_DIR", tmp_path),
            patch(
                "scripts.regenerate.regenerate_prip_file",
                return_value=[prip_path],
            ) as mock_prip,
            patch(
                "scripts.regenerate.regenerate_navwarn_file",
                return_value=[nw_path],
            ) as mock_nw,
        ):
            stats = regenerate_history(dry_run=False)

        mock_prip.assert_called_once()
        mock_nw.assert_called_once()
        assert stats["history_written"] == 2

    def test_raw_snapshots_are_skipped_and_features_regenerated(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.INFO)
        snapshot = tmp_path / "2026" / "NAVAREAXIX" / "NAVAREAXIX_2026-10-25.json"
        snapshot.parent.mkdir(parents=True)
        snapshot.write_text('[{"message": "raw API data"}]', encoding="utf-8")
        original_snapshot = snapshot.read_bytes()
        feature = tmp_path / "2025" / "navwarns" / "NAVAREA_XX_1_25.json"
        _write_json(feature, _minimal_navwarn_feature())

        with patch("scripts.regenerate.HISTORY_DIR", tmp_path):
            stats = regenerate_history()

        assert snapshot.read_bytes() == original_snapshot
        assert stats == {
            "history_processed": 1,
            "history_written": 1,
            "history_skipped": 1,
        }
        regenerated = json.loads(feature.read_text(encoding="utf-8"))
        assert regenerated["type"] == "Feature"
        assert regenerated["geometry"] is None
        assert str(snapshot) in caplog.text

    def test_non_feature_and_invalid_properties_are_reported(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        other = tmp_path / "2026" / "navwarns" / "other.json"
        invalid = tmp_path / "2026" / "navwarns" / "invalid.json"
        _write_json(other, {"message": "not a feature"})
        _write_json(invalid, {"type": "Feature", "properties": []})

        with patch("scripts.regenerate.HISTORY_DIR", tmp_path):
            stats = regenerate_history()

        assert stats["history_processed"] == 0
        assert stats["history_skipped"] == 2
        assert str(other) in caplog.text
        assert str(invalid) in caplog.text


# ------------------------------------------------------------------
# PRIP files survive regeneration (no deletion)
# ------------------------------------------------------------------


class TestPripFilesNotDeleted:
    """Ensure PRIP files in history are never deleted.

    The navwarn handler deletes original files when re-parsing
    splits them into group files.  PRIP files must not go through
    that code path.
    """

    def test_prip_file_survives_regenerate_prip(
        self,
        tmp_path: Path,
    ) -> None:
        """regenerate_prip_file never deletes the source file."""
        prip_dir = tmp_path / "prips"
        prip_dir.mkdir(parents=True)
        prip_path = prip_dir / "PRIP_ARKHANGELSK_1_25.json"
        _write_json(prip_path, _minimal_prip_feature())

        result = regenerate_prip_file(prip_path, prip_dir, dry_run=False)
        assert prip_path.exists(), "PRIP file must not be deleted"
        assert len(result) >= 1


# ------------------------------------------------------------------
# current/navwarns.geojson rebuild
# ------------------------------------------------------------------


class TestRebuildCurrentGeojson:
    """Verify rebuilding of current/navwarns.geojson from source features."""

    def test_live_time_boundaries_and_duplicate_identity(self, tmp_path, monkeypatch):
        from scripts import regenerate

        nav = tmp_path / "navwarns"
        out = tmp_path / "navwarns.geojson"
        monkeypatch.setattr(regenerate, "NAVWARNS_DIR", nav)
        monkeypatch.setattr(regenerate, "PRIPS_DIR", tmp_path / "prips")
        monkeypatch.setattr(regenerate, "CURRENT_DIR", tmp_path)
        monkeypatch.setattr(regenerate, "CURRENT_GEOJSON_PATH", out)
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        features = [
            {"id": fid, "type": "Feature", "properties": {"body": body, **dates}}
            for fid, body, dates in [
                ("recent", "one", {"valid_from": "2026-09-02T00:00:00.000001Z"}),
                ("recent", "one", {"valid_from": "2026-09-02T00:00:00.000001Z"}),
                ("recent", "two", {}),
                ("stale", "", {"valid_from": "2026-09-02T00:00:00Z"}),
                ("expired", "", {"valid_until": "2026-12-01T01:00:00+01:00"}),
                ("active", "", {"valid_from": "2025-01-01T00:00:00Z",
                                "valid_until": "2026-12-01T00:00:00.000001Z"}),
            ]
        ]
        _write_json(nav / "input.json", {"type": "FeatureCollection", "features": features})
        assert rebuild_current_geojson(now=now) == 3
        assert {(f["id"], f["properties"]["body"]) for f in json.loads(out.read_text())["features"]} == {
            ("recent", "one"), ("recent", "two"), ("active", "")}

    def test_rebuild_current_geojson_writes_feature_collection(
        self,
        tmp_path: Path,
    ) -> None:
        """Rebuild includes both navwarn and PRIP features."""
        current_dir = tmp_path / "current"
        navwarns_dir = current_dir / "navwarns"
        prips_dir = current_dir / "prips"
        navwarns_dir.mkdir(parents=True)
        prips_dir.mkdir(parents=True)

        nw_feat = _minimal_navwarn_feature("NAVAREA XX 9/25")
        prip_feat = _minimal_prip_feature("PRIP WEST 8/25")
        _write_json(navwarns_dir / "NAVAREA_XX_9_25.json", nw_feat)
        _write_json(prips_dir / "PRIP_WEST_8_25.json", prip_feat)

        out_path = current_dir / "navwarns.geojson"
        with (
            patch("scripts.regenerate.CURRENT_DIR", current_dir),
            patch("scripts.regenerate.NAVWARNS_DIR", navwarns_dir),
            patch("scripts.regenerate.PRIPS_DIR", prips_dir),
            patch("scripts.regenerate.CURRENT_GEOJSON_PATH", out_path),
        ):
            count = rebuild_current_geojson(dry_run=False)

        assert count == 2
        assert out_path.exists()
        data = json.loads(out_path.read_text(encoding="utf-8"))
        assert data["type"] == "FeatureCollection"
        assert len(data["features"]) == 2
        ids = {f.get("id") for f in data["features"]}
        assert ids == {"NAVAREA XX 9/25", "PRIP WEST 8/25"}

    def test_regenerate_all_invokes_rebuild_current_geojson(
        self,
        tmp_path: Path,
    ) -> None:
        """Full regeneration should rebuild current/navwarns.geojson."""
        missing_navwarns = tmp_path / "missing-navwarns"
        missing_prips = tmp_path / "missing-prips"
        with (
            patch("scripts.regenerate.regenerate_history", return_value={}),
            patch("scripts.regenerate.rebuild_current_geojson") as mock_rebuild,
            patch("scripts.regenerate.build_archives.main"),
            patch("scripts.regenerate.NAVWARNS_DIR", missing_navwarns),
            patch("scripts.regenerate.PRIPS_DIR", missing_prips),
        ):
            regenerate_all(dry_run=False)

        mock_rebuild.assert_called_once_with(dry_run=False)
