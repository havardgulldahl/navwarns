"""Exercise the map's warning classification using its actual JavaScript."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is unavailable")
def test_shareable_warning_and_map_links() -> None:
    html = (Path(__file__).parents[1] / "docs/index.html").read_text()
    script = html[html.index("function shareUrl("):html.index("function writeUrl(")] + """
        const assert = require('node:assert/strict');
        const location = {href: 'https://example.org/navwarns/?date=2020-01-01&layers=grid&other=1'};
        const viewDate = new Date('2025-07-17T23:59:59Z');
        const selectedId = 'HYDROARC 178/25(15)#grp1';
        const fixedDate = false;
        const activeOnly = true;
        const mainCategories = [{value:'military'}, {value:'Marine Operations'}];
        const hiddenCategories = new Set(['military']);
        const enabledLayers = () => '';
        const defaultLayers = 'grid';
        const map = {getCenter: () => ({lat:74.5, lng:32.1}), getZoom: () => 5};
        const link = kind => Object.fromEntries(new URL(shareUrl(kind)).searchParams);
        const live = {other:'1'};
        const day = {...live, date:'2025-07-17'};
        const warning = {...day, warning:selectedId};
        assert.deepEqual(link('live'), live);
        assert.deepEqual(link('date'), day);
        assert.deepEqual(link('warning'), warning);
        assert.deepEqual(link('view'), {...warning, active:'1', category:'Marine Operations',
            layers:'', map:'74.5,32.1,5'});
    """
    subprocess.run(["node", "-e", script], check=True)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is unavailable")
def test_popup_cancellation_attribution() -> None:
    html = (Path(__file__).parents[1] / "docs/index.html").read_text()
    script = (
        html[html.index("function escapeHtml("):html.index("function ensureDateHasTimezone(")]
        + html[html.index("function buildPopup("):html.index("function buildPickerPopup(")]
        + """
        const assert = require('node:assert/strict');
        const getSourceLabel = getTimespanText = getCategoryColor = cachePopupFeature = () => '';
        const popup = cancelled_by => buildPopup({properties: {cancelled_by}});
        assert.ok(popup('NAVAREA XIX 30/25').includes('<strong>Cancelled by: NAVAREA XIX 30/25</strong>'));
        assert.ok(popup('self').includes('<strong>Cancelled by: self</strong>'));
        assert.ok(popup('<id>').includes('&lt;id&gt;'));
        assert.ok(!popup(null).includes('Cancelled by:'));
        assert.ok(!popup(undefined).includes('Cancelled by:'));
        """
    )
    subprocess.run(["node", "-e", script], check=True)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is unavailable")
def test_general_warning_classification() -> None:
    script = r"""
        const assert = require('node:assert/strict');
        const fs = require('node:fs');
        const vm = require('node:vm');
        const html = fs.readFileSync('docs/index.html', 'utf8');
        const start = html.indexOf('        function hasValidGeometry(');
        const end = html.indexOf('        const generalWarningsControl', start);
        assert(start >= 0 && end > start);
        const context = {};
        vm.createContext(context);
        vm.runInContext(html.slice(start, end), context);
        const classify = context.isGeneralWarning;
        const area = {
            type: 'Feature',
            id: 'NAVAREA XIX 1/26',
            properties: {hazard_type: 'general', eventclass: 'NA19'},
            geometry: {type: 'Polygon', coordinates: [[
                [-5, 65], [-5, 75], [-35, 75], [-35, 90], [30, 90],
                [30, 71], [31.7167, 70.3667], [31.1033, 69.9744],
                [30.8211, 69.7947], [30, 65], [-5, 65]
            ]]}
        };
        assert.equal(classify(area), true, 'whole-area notices belong in the panel');
        const reversed = structuredClone(area);
        reversed.geometry.coordinates[0].reverse();
        assert.equal(classify(reversed), true, 'ring orientation must not matter');
        for (const geometry of [null, {type: 'Point', coordinates: []}]) {
            assert.equal(classify({...area, geometry}), true, 'retain unlocated warnings');
        }
        for (const geometry of [
            {type: 'Point', coordinates: [15, 70]},
            {type: 'MultiPoint', coordinates: [[15, 70], [16, 71]]},
            {type: 'Polygon', coordinates: [[[15, 70], [16, 70], [16, 71], [15, 70]]]}
        ]) {
            assert.equal(classify({...area, geometry}), false,
                'georeferenced general warnings must remain on the map');
        }
        const otherArea = structuredClone(area);
        otherArea.geometry.coordinates[0][0][0] = -6;
        assert.equal(classify(otherArea), false, 'do not hide different hazard polygons');
    """
    result = subprocess.run(
        ["node", "-e", script],
        cwd=Path(__file__).parents[1],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
