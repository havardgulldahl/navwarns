import json

import pytest

from scripts import scraper_navareai as ukho
from scripts.build_archives import _scan_daily_presence


COASTAL = '<tr><td id="Reference_0">WZ 7/26</td></tr>'
SUMMARY = '<tr><td id="Reference_1">NAVAREA I 4/26</td></tr>'
DETAIL = """<tr id="collapse_1"><td>
<h2 class="warning-reference">NAVAREA I 4/26</h2>
<h3 class="warning-date-time">012300 UTC Dec 26</h3>
<pre class="warning-description">BUOY AT 50-30.0N 001-15.0W.
2. CANCEL NAVAREA I 3/26.</pre></td></tr>"""


def page(rows):
    return f'<table class="rnw-allwarnings-table">{COASTAL}{rows}</table>'.encode()


def test_snapshot_lifecycle(tmp_path):
    current, history = tmp_path / "current", tmp_path / "history"
    ukho.run(page(SUMMARY + DETAIL), current, history)
    path, = (current / "navwarns").glob("*.json")
    feature = json.loads(path.read_bytes())
    assert feature["id"] == "NAVAREA I 4/26"
    assert feature["properties"]["dtg"].startswith("2026-12-01T23:00")
    assert feature["geometry"]["coordinates"] == [-1.25, 50.5]
    snapshot, = history.glob("*/NAVAREAI/*.html")
    observed = tmp_path / "observations/NAVAREAI"
    observed.mkdir(parents=True)
    (observed / "NAVAREAI_2026-12-01.html").write_bytes(snapshot.read_bytes())

    timestamp = current / ".scrape_timestamp_NAVAREAI"
    before = timestamp.read_bytes()
    with pytest.raises(ValueError, match="Incomplete"):
        ukho.run(page(SUMMARY), current, history)
    assert path.exists() and timestamp.read_bytes() == before

    other = path.with_name("NAVAREA_XIX_4_26.json")
    other.touch()
    ukho.run(page(""), current, history)
    assert other.exists() and not path.exists()
    assert (history / "2026/navwarns" / path.name).exists()
    (observed / "NAVAREAI_2026-12-02.html").write_bytes(snapshot.read_bytes())
    assert _scan_daily_presence(observed.parent) == (
        {"NAVAREA I 4/26": "2026-12-01"}, {"NAVAREA I 4/26": "2026-12-01"}
    )
