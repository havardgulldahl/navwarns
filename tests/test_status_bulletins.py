import json
from pathlib import Path

from scripts.build_archives import build_archive
from scripts.status_bulletins import parse_status_bulletin, published_features


def test_stored_navarea_activity_predates_first_observation():
    props = {"msg_id": "NAVAREA XX 175/26", "year": 2026, "dtg": None,
             "valid_from": "2026-12-17", "valid_until": "2026-12-30T15:00:00Z",
             "body": "ROCKET LAUNCHING 0930 TO 1100 AND 1230 TO 1400 UTC DAILY "
                     "28 NOV TO 30 DEC IN AREA. CANCEL THIS MSG 301500 UTC DEC 26."}
    published_features([{"properties": props}])
    assert props["active_from"] == "2026-11-28"
    assert props["active_until"] == "2026-12-30"
    assert props["valid_from"] == "2026-12-17"
    assert props["valid_until"] == "2026-12-30T15:00:00Z"


def test_published_labels_for_stored_features():
    features = [{"properties": {"body": body, "category": category, "hazard_type": hazard}}
                for body, category, hazard in (
                    ("1. RIGLIST. CORRECT AT 0600", "navigation", "shoals"),
                    ("NAVAL EXERCISE", "other", "general"),
                    ("CABLE SURVEY OPERATIONS", "cable", "cable"),
                    ("SURVEY OPERATIONS TOWING CABLES", "cable", "cable"),
                    ("DISTRESS SIGNAL RECEIVED", "accident", "distress report"),
                    ("GENERAL NOTICE TO MARINERS", None, "general"),
                )]
    assert [f["properties"]["category"] for f in published_features(features)] == [
        "Rig list", "military", "cable", "Marine Operations", "Distress/SAR", "other"
    ]


def test_hydroarc_summary_and_mixed_warning():
    source = Path(__file__).parents[1] / "history/2026/navwarns/HYDROARC_108_26.json"
    feature = json.loads(source.read_text())
    refs = parse_status_bulletin(feature)
    assert refs is not None
    assert len(refs["active"]) == 15
    assert "HYDROARC 198/22" in refs["active"]
    assert refs["cancelled"] == {"HYDROARC 102/26"}
    feature["properties"]["body"] += "\n4. GNSS interference reported."
    assert parse_status_bulletin(feature) is None


def test_audit_and_cross_cancel_before_archive_filter(tmp_path, capsys):
    history = tmp_path / "2026"
    history.mkdir()
    warning = {"type": "Feature", "id": "NAVAREA XIX 10/26", "properties": {
        "valid_from": "2026-01-01", "body": "Drifting buoy."
    }}
    bulletin = {"type": "Feature", "id": "NAVAREA XIX 12/26", "properties": {
        "body": "NAVAREA XIX WARNINGS INFORCE AT 141830 UTC AUG 26\n"
                "2025 SERIES: 161\n2. CANCEL NAVAREA XIX 10/26",
        "valid_from": "2026-08-14", "cancellations": ["NAVAREA XIX 10/26"]
    }}
    previous = {"id": "NAVAREA XIX 161/25", "properties": {
        "valid_from": "2025-01-01", "valid_until": "2026-08-01"
    }}
    (tmp_path / "archive2025.geojson").write_text(json.dumps({"features": [previous]}))
    for name, f in [("warning", warning), ("bulletin", bulletin)]:
        (history / f"{name}.json").write_text(json.dumps(f))
    assert build_archive(2026, history, tmp_path, extra_cancel_dirs=[]) == 1
    features = json.loads((tmp_path / "archive2026.geojson").read_text())["features"]
    assert [f["id"] for f in features] == [warning["id"]]
    assert features[0]["properties"]["valid_until"] == "2026-08-14"
    assert "161/25 reported active" in capsys.readouterr().out
    assert json.loads((history / "bulletin.json").read_text()) == bulletin
