"""Exercise nightly shell steps without scraping or publishing."""

import json
import re
import os
import sys
import subprocess
from pathlib import Path

import pytest
import yaml


WORKFLOWS = Path(__file__).parents[1] / ".github/workflows"


def _steps() -> list[dict]:
    return yaml.safe_load((WORKFLOWS / "scrape-batch.yml").read_text())["jobs"]["publish"]["steps"]


def test_schedules_route_separate_batches_and_dispatch_runs_both() -> None:
    workflow = yaml.load((WORKFLOWS / "scrape.yml").read_text(), Loader=yaml.BaseLoader)
    schedules = workflow["on"]["schedule"]
    assert "workflow_dispatch" in workflow["on"]
    assert len({schedule["cron"] for schedule in schedules}) == 2
    for batch, schedule in zip(("early", "late"), schedules, strict=True):
        job = workflow["jobs"][batch]
        assert job["if"] == (
            f"github.event_name == 'workflow_dispatch' || github.event.schedule == '{schedule['cron']}'"
        )
        assert job["uses"] == "./.github/workflows/scrape-batch.yml"
        assert job["with"]["batch"] == batch


def test_batches_cover_scrapers_once_and_are_best_effort() -> None:
    scrapers = {
        "early": ["scripts/scraper.py", "scripts/scraper_rosatom.py", "scripts/scraper_prips.py"],
        "late": ["scripts/scraper_navareaxix_api.py --source all", "scripts/scraper_navtex_sweden.py",
                 "-m scripts.scraper_navareai", "scripts/scraper_andoya.py"],
    }
    steps = [step for step in _steps() if "scraper" in step.get("run", "")]
    assert all(step.get("continue-on-error") is True for step in steps)
    assert len(steps) == sum(map(len, scrapers.values()))
    for batch, commands in scrapers.items():
        assert sorted(step["run"] for step in steps if step["if"] == f"inputs.batch == '{batch}'") == sorted(
            "python " + command for command in commands
        )


def test_merge_skips_unsupported_json_shapes(tmp_path: Path) -> None:
    navwarns = tmp_path / "current/navwarns"
    navwarns.mkdir(parents=True)
    (tmp_path / "current/prips").mkdir()
    (tmp_path / "scripts").symlink_to(Path(__file__).parents[1] / "scripts")
    valid = {
        "type": "Feature", "id": "valid", "geometry": None,
        "properties": {"cancelled_by": None, "corrections": [], "count": 0, "flag": False},
    }
    payloads = [
        valid,
        {"type": "Feature", "id": "NAVAREA XIX 12/26",
         "properties": {"body": "CANCEL NAVAREA XIX 10/26."}},
        None,
        123,
        {"type": "FeatureCollection", "features": 123},
        {"type": "Feature", "properties": ["invalid"]},
        {
            "type": "FeatureCollection",
            "features": [valid, None, {"warningnumber": "1/26"}],
        },
        {
            "type": "Feature",
            "id": "bad-date",
            "properties": {"valid_until": 123},
        },
    ]
    for index, payload in enumerate(payloads):
        (navwarns / f"{index}.json").write_text(
            json.dumps(payload) + "\n", encoding="utf-8"
        )
    step = next(
        step
        for step in _steps()
        if step.get("name", "").startswith("Merge individual features")
    )

    result = subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        cwd=tmp_path,
        env={**os.environ, "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    raw = (tmp_path / "current/navwarns.geojson").read_text()
    merged = json.loads(raw)
    assert raw == json.dumps(merged, ensure_ascii=False, separators=(",", ":"))
    assert merged["features"] == [{**valid, "properties": {"count": 0, "flag": False}}]


@pytest.mark.parametrize("has_current", [False, True])
def test_publish_handles_missing_optional_files(
    tmp_path: Path, has_current: bool
) -> None:
    (tmp_path / "current").mkdir()
    (tmp_path / "history").mkdir()
    (tmp_path / "docs").mkdir()
    timestamp = "2026-10-14T00:00:00+00:00\n"
    (tmp_path / "current/.scrape_timestamp_PRIP").write_text(timestamp)
    if has_current:
        (tmp_path / "current/navwarns.geojson").write_text("{}")
    step = next(step for step in _steps() if step.get("name", "").startswith("Stage map"))
    (tmp_path / "docs/scrape_timestamp_HYDROARC.txt").write_text("previous")
    (tmp_path / "current/.scrape_timestamp_NAVCO").write_text("other batch")

    result = subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        cwd=tmp_path,
        env={
            "PATH": "/usr/bin:/bin",
            "BATCH": "early",
        },
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "docs/scrape_timestamp_PRIP.txt").read_text() == timestamp
    assert (tmp_path / "docs/scrape_timestamp_HYDROARC.txt").read_text() == "previous"
    assert not (tmp_path / "docs/scrape_timestamp_NAVCO.txt").exists()
    assert (tmp_path / "docs/navwarns.geojson").exists() is has_current


def test_published_timestamps_are_all_listed_in_legend(tmp_path: Path) -> None:
    sources = {
        "HYDROARC": "HYDRO/ARC",
        "NAVAREAXX": "NAVAREA XX",
        "NAVAREAXIX": "NAVAREA XIX",
        "NAVAREAI": "NAVAREA I",
        "PRIP": "PRIP",
        "NAVCO": "NAVCO",
        "NAVTEX_SE": "NAVTEX Sweden",
        "ANDOYA": "Andøya",
    }
    (tmp_path / "current").mkdir()
    (tmp_path / "history").mkdir()
    (tmp_path / "docs").mkdir()
    for source in sources:
        (tmp_path / f"current/.scrape_timestamp_{source}").write_text(source)

    step = next(step for step in _steps() if step.get("name", "").startswith("Stage map"))
    for batch in ("early", "late"):
        subprocess.run(
            ["bash", "-e", "-c", step["run"]],
            cwd=tmp_path,
            env={"PATH": "/usr/bin:/bin", "BATCH": batch},
            check=True,
        )
    for source in sources:
        assert (tmp_path / f"docs/scrape_timestamp_{source}.txt").read_text() == source

    html = (Path(__file__).parents[1] / "docs/index.html").read_text(encoding="utf-8")
    entries = re.findall(
        r"\{\s*file:\s*'scrape_timestamp_([A-Z_]+)\.txt',\s*label:\s*'([^']+)'\s*\}",
        html,
    )
    assert len(entries) == len(sources)
    assert dict(entries) == sources
