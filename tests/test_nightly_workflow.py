"""Exercise nightly shell steps without scraping or publishing."""

import json
import re
import os
import sys
import subprocess
from pathlib import Path

import pytest
import yaml


def _steps() -> list[dict]:
    workflow = Path(__file__).parents[1] / ".github/workflows/scrape.yml"
    return yaml.safe_load(workflow.read_text())["jobs"]["scrape"]["steps"]


def test_scrapers_are_best_effort() -> None:
    scrapers = [
        step
        for step in _steps()
        if step.get("run", "").startswith("python scripts/scraper")
    ]
    assert scrapers
    assert all(step.get("continue-on-error") is True for step in scrapers)


def test_merge_skips_unsupported_json_shapes(tmp_path: Path) -> None:
    navwarns = tmp_path / "current/navwarns"
    navwarns.mkdir(parents=True)
    (tmp_path / "current/prips").mkdir()
    (tmp_path / "scripts").symlink_to(Path(__file__).parents[1] / "scripts")
    valid = {"type": "Feature", "id": "valid", "properties": {"cancelled_by": None}}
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
    merged = json.loads((tmp_path / "current/navwarns.geojson").read_text())
    assert merged["features"] == [valid]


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
    step = next(step for step in _steps() if step.get("name") == ("Commit and push"))
    script = "git() { return 0; }\n" + step["run"]

    result = subprocess.run(
        ["bash", "-e", "-c", script],
        cwd=tmp_path,
        env={
            "PATH": "/usr/bin:/bin",
            "GITHUB_TOKEN": "",
            "GITHUB_REPOSITORY": "test/test",
        },
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "docs/scrape_timestamp_PRIP.txt").read_text() == timestamp
    assert not (tmp_path / "docs/scrape_timestamp_NAVCO.txt").exists()
    assert (tmp_path / "docs/navwarns.geojson").exists() is has_current


def test_published_timestamps_are_all_listed_in_legend(tmp_path: Path) -> None:
    sources = {
        "HYDROARC": "HYDRO/ARC",
        "NAVAREAXX": "NAVAREA XX",
        "NAVAREAXIX": "NAVAREA XIX",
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

    step = next(step for step in _steps() if step.get("name") == "Commit and push")
    result = subprocess.run(
        ["bash", "-e", "-c", "git() { return 0; }\n" + step["run"]],
        cwd=tmp_path,
        env={
            "PATH": "/usr/bin:/bin",
            "GITHUB_TOKEN": "",
            "GITHUB_REPOSITORY": "test/test",
        },
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    for source in sources:
        assert (tmp_path / f"docs/scrape_timestamp_{source}.txt").read_text() == source

    html = (Path(__file__).parents[1] / "docs/index.html").read_text(encoding="utf-8")
    entries = re.findall(
        r"\{\s*file:\s*'scrape_timestamp_([A-Z_]+)\.txt',\s*label:\s*'([^']+)'\s*\}",
        html,
    )
    assert len(entries) == len(sources)
    assert dict(entries) == sources
