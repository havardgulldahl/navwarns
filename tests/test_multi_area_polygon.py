"""Regression test for messages containing multiple named areas (AREA 1, AREA 2, …).

Each named area is bounded by labelled vertices (A., B., C., D.) which must be
collected into a single polygon per area, not split into individual points.

Test input:  tests/test_data/test_message_XIX_rocket_debris.txt
Expected:    tests/test_data/test_message_XIX_rocket_debris_expected.geojson
"""

import json
import math
import pathlib

import pytest
from shapely.geometry import shape

from scripts.parser import NavwarnMessage, parse_coordinate_groups, parse_coordinates_with_metadata, parse_navwarns

DATA_DIR = pathlib.Path(__file__).parent / "test_data"
MESSAGE_FILE = DATA_DIR / "test_message_XIX_rocket_debris.txt"
EXPECTED_FILE = DATA_DIR / "test_message_XIX_rocket_debris_expected.geojson"


def test_rocket_sector_and_numbered_danger_area():
    msg = NavwarnMessage.from_text("", """TWO HAZARD AREAS.
AREA 1. A SECTOR WITH ORIGIN IN POS. 69-17.64N 016-01.11E
TRUE BEARING: 310-348. SECTOR LENGTH: 9 NM
AREA 2. AN AREA WITHIN THE FOLLOWING COORDINATES.
A. 69-21N 015-27E
B. 69-30N 016-15E
C. 70-04N 015-57E
D. 69-21N 015-27E""")
    sector, boundary = msg.to_geojson_features()
    assert sector["geometry"]["type"] == "Polygon"
    assert len(sector["geometry"]["coordinates"][0]) > 4
    assert boundary["geometry"]["coordinates"] == [[
        [15.45, 69.35], [16.25, 69.5], [15.95, 70 + 4 / 60], [15.45, 69.35]
    ]]


def test_published_area_with_unicode_and_short_longitudes_preserves_invalid_ring():
    body = """TRAFFIC IS REQUESTED TO BE AWARE OF THE FOLLOWING AREA:
A. 67–19.3N 16–06.6E
B. 70–36.2N 13–59.7E
C. 70–39.3N 12–37.3E
D. 70–09.4N 12–34.8E
E. 69-15.6N 15-57.6E"""
    feature, = NavwarnMessage.from_text("", body).to_geojson_features()
    geom = feature["geometry"]
    assert geom["type"] == "Polygon"
    assert len(geom["coordinates"][0]) == 6
    assert not shape(geom).is_valid
    assert "source ring retained" in feature["properties"]["invalid_geometries"][0]


def test_repeated_named_areas_are_not_split_into_points():
    body = """FOLLOWING HAZARD AREAS:
HAZARD AREA UPRANGE
A. 69-00N 015-00E
B. 69-30N 015-00E
C. 69-30N 015-30E
HAZARD AREA DOWN RANGE
A. 70-00N 016-00E
B. 70-30N 016-00E
C. 70-30N 016-30E
"""
    features = NavwarnMessage.from_text("", body + body).to_geojson_features()
    assert len(features) == 2
    assert all(f["geometry"]["type"] == "Polygon" for f in features)
    assert all(len(f["geometry"]["coordinates"][0]) == 4 for f in features)


@pytest.mark.parametrize("repeated", [False, True])
def test_navarea_xix_18_26_lettered_areas(repeated):
    warning = """NAVAREA XIX 18/26
BARENTS SEA
1.DANGEROUS AREAS TO NAVIGATION DUE TO ROCKET CARRIER ELEMENTS FALL
02 TO 12 FEB DAILY FROM 1500 TO 2200 UTC
BOUNDED BY:
AREA : A
A. 76-22.00N 021-55.00E
B. 75-24.00N 024-43.00E
C. 74-51.00N 021-45.00E
D. 75-50.00N 018-50.00E
E. 76-22.00N 021-55.00E

AREA : B
A. 70-56.00N 032-04.58E
B. 70-10.00N 033-40.00E
C. 69-54.00N 032-40.00E
D. 70-08.00N 032-04.58E
E. 70-15.00N 031-50.00E
F. 70-30.07N 031-50.00E
G. 70-36.22N 031-43.18E
H. 70-56.00N 032-04.58E
2.CANCEL THIS MSG 122200 UTC FEB 26"""
    body = warning + (" " + warning if repeated else "") + "\n3.PREVIOUS HF WARNINGS ISSUED NAVAREA XIX 174/25"
    msg, = parse_navwarns(body)
    features = msg.to_geojson_features()
    expected = [
        [(21, 55, 76, 22), (24, 43, 75, 24), (21, 45, 74, 51),
         (18, 50, 75, 50), (21, 55, 76, 22)],
        [(32, 4.58, 70, 56), (33, 40, 70, 10), (32, 40, 69, 54),
         (32, 4.58, 70, 8), (31, 50, 70, 15), (31, 50, 70, 30.07),
         (31, 43.18, 70, 36.22), (32, 4.58, 70, 56)],
    ]
    assert len(features) == 2
    for feature, vertices in zip(features, expected):
        assert feature["geometry"]["type"] == "Polygon"
        ring, = feature["geometry"]["coordinates"]
        assert len(ring) == len(vertices)
        for actual, (lon, lon_min, lat, lat_min) in zip(ring, vertices):
            assert actual == pytest.approx([lon + lon_min / 60, lat + lat_min / 60])
        assert feature["properties"]["body"] == body


def test_repeated_lettered_areas_with_changed_boundary_are_not_deduplicated():
    warning = """DANGEROUS AREAS TO NAVIGATION
BOUNDED BY:
AREA : A
A. 70-00N 030-00E
B. 70-10N 030-00E
C. 70-00N 030-10E
AREA : B
A. 71-00N 031-00E
B. 71-10N 031-00E
C. 71-00N 031-10E
"""
    changed = warning.replace("70-10N 030-00E", "70-20N 030-00E")
    features = NavwarnMessage.from_text("", warning + changed).to_geojson_features()
    assert len(features) == 4
    assert all(feature["geometry"]["type"] == "Polygon" for feature in features)
    assert features[0]["geometry"] != features[2]["geometry"]


def test_navarea_xix_114_25_bounded_area_is_one_polygon():
    body = """NAVAREA XIX 114/25
1. GNSS/GPS JAMMING WILL TAKE PLACE ON THE COAST OF VESTERAALEN AND IN THE ADJACENT AREA IN THE NORWEGIAN SEA. PERIOD 11 TO 19 SEP 2025, MAIN ACTIVITY WITHIN 06:00 TO 16:00 UTC

2. BOUNDED BY THE FOLLOWING COORDINATES:
\u00a0
A. 70-00.00N 013-24.00E
B. 70-00.00N 016-30.00E
C. 69-15.00N 016-30.00E
D. 68-42.00N 013-24.00E
E. 70-00.00N 013-24.00E

3. REFFERS TO NOTICE TO MARINERS/EFS 16-2025 (HTTPS://WWW.KARTVERKET.NO/EN/AT-SEA/EFS)"""
    msg, = parse_navwarns(body)
    feature, = msg.to_geojson_features()
    assert feature["geometry"] == {
        "type": "Polygon",
        "coordinates": [[[13.4, 70.0], [16.5, 70.0], [16.5, 69.25],
                         [13.4, 68.7], [13.4, 70.0]]],
    }
    assert feature["properties"]["body"] == body
    assert msg.parse_issues == []


@pytest.mark.parametrize("heading", [
    "SEISMIC SURVEY IN AREA B0UND BY.",
    "SEISMIC SURVEY IN AREA BORDERED BY FOLLOWING POSITIONS:",
    "SCIENTIFIC INSTRUMENTS IN THE AREA GIVEN BY THE WAYPOINTS BELOW:",
    "AREA DANGEROUS TO NAVIGATION",
    "NOTIFICATION AREA 1:",
    "NAVAL EXERCISES\nIN AREA",
])
def test_published_area_variants_export_a_polygon(heading):
    body = f"""{heading}
A. 70-00N 030-00E
B. 70-10N 030-00E
C. 70-10N 030-10E
D. 70-00N 030-10E"""
    feature, = NavwarnMessage.from_text("", body).to_geojson_features()
    assert feature["geometry"] == {
        "type": "Polygon",
        "coordinates": [[[30, 70], [30, 70 + 10 / 60],
                         [30 + 10 / 60, 70 + 10 / 60],
                         [30 + 10 / 60, 70], [30, 70]]],
    }


def test_unlabelled_misspelt_bounded_area_is_a_polygon():
    body = """SEISMIC SURVEY
AREA BOUNDEED BY:
73-17.3N 028-57.3E
73-13.5N 030-52.9E
72-21.6N 030-02.1E
72-25.0N 028-11.9E"""
    feature, = NavwarnMessage.from_text("", body).to_geojson_features()
    assert feature["geometry"]["type"] == "Polygon"
    assert len(feature["geometry"]["coordinates"][0]) == 5


def test_closed_seismic_survey_boundary_is_a_polygon_but_open_list_is_not():
    body = """SEISMIC SURVEY IN THE FOLLOWING POSITION:
A. 70-00N 030-00E
B. 70-10N 030-00E
C. 70-00N 030-10E
D. 70-00N 030-00E"""
    feature, = NavwarnMessage.from_text("", body).to_geojson_features()
    assert feature["geometry"]["type"] == "Polygon"
    open_features = NavwarnMessage.from_text("", body.rsplit("\n", 1)[0]).to_geojson_features()
    assert all(feature["geometry"]["type"] != "Polygon" for feature in open_features)


def test_malformed_zero_minute_separator_is_corrected_and_reported():
    body = """SEISMIC SURVEY IN AREA B0UND BY.
A.66-43.0N 010-56.0E
B.67-06.0N 009-27.0E
C.66-44.0N 008-45.0E
D.66-56.0N 007-57.0E
E.66-14.0N 006-32.0E
F.65.33.0N 008-57.0E"""
    msg = NavwarnMessage.from_text("", body)
    feature, = msg.to_geojson_features()
    assert feature["geometry"]["type"] == "Polygon"
    assert feature["geometry"]["coordinates"][0][-2] == pytest.approx([8.95, 65.55])
    assert msg.corrections[0]["before"] == "65.33.0N"
    assert msg.corrections[0]["after"] == "65-33.0N"
    assert "corrected lat 65.33.0N" in feature["properties"]["invalid_geometries"][0]
    assert parse_coordinates_with_metadata(body, auto_correct=False)[1]
    assert parse_coordinates_with_metadata(body.replace("65.33.0N", "65.33.5N"))[1]


@pytest.mark.parametrize("heading,radius", [
    ("THE EXERCISE AREAS ARE WITHIN A RADIUS OF 10 NM FROM THE FOLLOWING POSITIONS: WGS84 DATUM", 10),
    ("FOLLOWING DANGER AREA WITH A RADIUS OF 4NM FROM THE POSITIONS:", 4),
])
def test_radius_zones_cover_each_published_center(heading, radius):
    body = f"""{heading}
A. 70-15.0 N 014-45.0 E PRIMARY AREA
B. 68-45.0 N 002-15.0 E SECONDARY AREA"""
    features = NavwarnMessage.from_text("", body).to_geojson_features()
    assert len(features) == 2
    for feature, (lat, lon) in zip(features, [(70.25, 14.75), (68.75, 2.25)]):
        assert feature["geometry"]["type"] == "Polygon"
        ring, = feature["geometry"]["coordinates"]
        assert len(ring) == 73
        assert ring[0] == ring[-1]
        first_lon, first_lat = ring[0]
        assert first_lon == pytest.approx(lon)
        assert math.radians(first_lat - lat) * 6371008.8 == pytest.approx(radius * 1852)


def test_single_radius_zone_and_unrelated_positions():
    body = """DANGER AREA WITH A RADIUS OF 4NM FROM THE POSITIONS:
A. 70-00N 030-00E"""
    feature, = NavwarnMessage.from_text("", body).to_geojson_features()
    assert feature["geometry"]["type"] == "Polygon"
    assert len(feature["geometry"]["coordinates"][0]) == 73
    for other in (body + "\nREFERENCE POSITION 69-00N 029-00E",
                  "A. 69-00N 029-00E BUOY\n" + body,
                  body + "\nNOTES:\nB. 69-00N 029-00E BUOY"):
        assert all(f["geometry"]["type"] != "Polygon"
                   for f in NavwarnMessage.from_text("", other).to_geojson_features())


def test_repeated_bare_navarea_warning_deduplicates_but_keeps_body():
    warning = """NAVAREA 57/19
BARENTS SEA
1. DRIFTING ICEBERG OBSERVED IN POS 76-02.8N 032-15.3E"""
    body = warning + "\n2. CANCEL THIS MSG\n" + warning + "\n2. PREVIOUS HF WARNINGS ISSUED NAVAREA XIX 16/19"
    msg = NavwarnMessage.from_text("", body)
    feature, = msg.to_geojson_features()
    assert feature["geometry"]["type"] == "Point"
    assert feature["geometry"]["coordinates"] == pytest.approx([32 + 15.3 / 60, 76 + 2.8 / 60])
    assert feature["properties"]["body"] == body


def test_same_coordinate_in_different_warning_text_is_not_deduplicated():
    body = """NAVAREA XIX 1/25
FIRST BUOY 70-00N 030-00E
NAVAREA XIX 1/25
SECOND BUOY 70-00N 030-00E"""
    msg = NavwarnMessage.from_text("", body)
    assert msg.coordinates == [(70, 30), (70, 30)]


def test_danger_area_and_anchored_ships_remain_distinct():
    body = """DANGER AREA:
A. N69-00 E015-00
B. N69-30 E015-00
C. N69-30 E015-30
D. N69-00 E015-00
SHIPS ANCHORED ON THE FOLLOWING POSITIONS:
A. N68-15 E15°30
B. N68-30 E15°45"""
    assert [f["geometry"]["type"] for f in NavwarnMessage.from_text("", body).to_geojson_features()] == [
        "Polygon", "Point", "Point",
    ]


def test_rocket_launcher_position_is_not_an_area_vertex():
    body = """ROCKET FIREING FROM ANDOYA ROCKET RANGE 69-17.7N 016-01.2E.
TWO PRECAUTION AREAS ESTABLISHED.
HAZARD AREA UPRANGE
A. 69-00N 015-00E
B. 69-30N 015-00E
C. 69-30N 015-30E
HAZARD AREA DOWN RANGE
A. 70-00N 016-00E
B. 70-30N 016-00E
C. 70-30N 016-30E
D. TO POSITION A."""
    features = NavwarnMessage.from_text("", body).to_geojson_features()
    assert [f["geometry"]["type"] for f in features] == ["Point", "Polygon", "Polygon"]
    assert features[0]["geometry"]["coordinates"] == pytest.approx([16 + 1.2 / 60, 69 + 17.7 / 60])


def test_numbered_impact_area_accepts_nonbreaking_spaces():
    body = """FOLLOWING PREDICTED IMPACT AREA ESTABLISHED:
1. 69-17.00N 016-12.60E\u00a0
2. 69-17.00N 016-22.30E\u00a0
3. 69-06.00N 016-24.00E\u00a0
4. 69-06.00N 016-02.50E"""
    feature, = NavwarnMessage.from_text("", body).to_geojson_features()
    assert feature["geometry"]["type"] == "Polygon"
    assert len(feature["geometry"]["coordinates"][0]) == 5


def test_incomplete_published_area_is_not_closed():
    body = """FOLLOWING DANGER AREA:
A. 69-00N 015-00E
B. 69-30N 015-00E
C. 69-XXN 015-30E
D. 69-00N 015-30E"""
    msg = NavwarnMessage.from_text("", body)
    assert msg.geometry != "polygon"


def test_malformed_hazard_boundary_is_an_open_line_with_diagnostic():
    body = """FOLLOWING HAZARD AREA:
A. 68-56.40N 014-16.50E
B. 69-39.78N 014-57.15E
C. 69-53.59N 015-40.83E
D. 68-56.40N 014.16.50E"""
    feature, = NavwarnMessage.from_text("", body).to_geojson_features()
    assert feature["geometry"]["type"] == "LineString"
    assert len(feature["geometry"]["coordinates"]) == 3
    assert "014.16.50E" in feature["properties"]["invalid_geometries"][0]


def test_numbered_area_circle_with_compact_longitude():
    body = """HAZARD AREAS:
AREA 1: CIRCLE WITH CENTER 70-42.9N-01335.9E AND RADIUS 36NM.
AREA 2: CORRIDOR WITH POSITIONS
A. 70-10.3N 014-28.0E.
B. 70-11.7N 014-34.7E.
C. 69-18.7N 016-04.0E.
D. 70-10.3N 014-28.0E."""
    circle, corridor = NavwarnMessage.from_text("", body).to_geojson_features()
    assert circle["geometry"]["type"] == corridor["geometry"]["type"] == "Polygon"
    assert len(circle["geometry"]["coordinates"][0]) > 50
    assert len(corridor["geometry"]["coordinates"][0]) == 4


def test_inline_danger_areas_keep_separate_boundaries():
    body = """FOLLOWING HAZARD AREAS:
DANGER AREA FIRST:A. 69-00.0 N 015-00.0 EB. 69-30.0 N 015-00.0 EC. 69-30.0 N 015-30.0 E
DANGER AREA SECOND:A. 70-00.0 N 016-00.0 EB. 70-30.0 N 016-00.0 EC. 70-30.0 N 016-30.0 E"""
    features = NavwarnMessage.from_text("", body).to_geojson_features()
    assert len(features) == 2
    assert all(f["geometry"]["type"] == "Polygon" for f in features)


def test_bounded_areas_remain_distinct():
    body = """IN AREAS BOUNDED BY:
A. 69-00N 015-00E
B. 69-30N 015-00E
C. 69-30N 015-30E
A. 70-00N 016-00E
B. 70-30N 016-00E
C. 70-30N 016-30E"""
    assert [f["geometry"]["type"] for f in NavwarnMessage.from_text("", body).to_geojson_features()] == [
        "Polygon", "Polygon",
    ]


def test_compact_coordinates_and_separated_circle_center():
    area = """FOLLOWING HAZARD AREA:
1. 6901.5N - 01529.4E
2. 6903.3N - 01432.0E
3. 6929.0N - 01432.0E"""
    feature, = NavwarnMessage.from_text("", area).to_geojson_features()
    assert feature["geometry"]["type"] == "Polygon"
    circle = """FOLLOWING HAZARD AREAS:
AREA 1: CIRCLE WITH CENTER IN POSITION 77-25.0N. 009-00.0E. WITH A RADIUS OF 30 NM.
AREA 2: CIRCLE WITH RADIUS OF 21 NM WITH CENTER 69-47.9N 015-10.6E"""
    features = NavwarnMessage.from_text("", circle).to_geojson_features()
    assert len(features) == 2
    assert all(f["geometry"]["type"] == "Polygon" for f in features)


def test_navarea_xix_155_22_lettered_points_form_one_hazard_area():
    msg, = parse_navwarns("""NAVAREA XIX 155/22
MARITIME TRAFFIC IS REQUESTED TO BE AWARE OF AND AVOID FOLLOWING HAZARD AREA

A.70-40.10N 015-04.80E
B.70-04.70N 016-30.70E
C.69-13.20N 013-52.90E
D.69-53.40N 012-23.03E
E.70-40.10N 015-04.80E""")
    feature, = msg.to_geojson_features()
    ring = [[lon, lat] for lat, lon in msg.coordinates]
    assert len(set(map(tuple, ring))) == 4 and ring[0] == ring[-1]
    assert feature["geometry"] == {"type": "Polygon", "coordinates": [ring]}
    assert shape(feature["geometry"]).is_valid


def test_navarea_xix_41_15_numbered_spaced_prefix_vertices():
    archive = pathlib.Path(__file__).resolve().parents[1] / "history/2015/navwarns/NAVAREA_XIX_41_15.json"
    msg, = parse_navwarns(json.loads(archive.read_text())["properties"]["body"])
    feature, = msg.to_geojson_features()
    ring = [[15 + 29.7 / 60, 69 + 1.8 / 60], [14 + 32 / 60, 69 + 3.5 / 60],
            [14 + 32 / 60, 69 + 29 / 60], [15 + 45.5 / 60, 69 + 29 / 60],
            [15 + 49.6 / 60, 69 + 11.6 / 60]]
    assert feature["geometry"] == {"type": "Polygon", "coordinates": [[*ring, ring[0]]]}
    assert shape(feature["geometry"]).is_valid
    assert "invalid_geometries" not in feature["properties"]


@pytest.mark.parametrize(("warning", "lengths"), [
    ("49_23", [9, 12, 6, 5, 5, 5]), ("2_19", [7, 5]), ("132_19", [9]),
    ("129_14", [16, 73, 73, 73]), ("133_14", [16, 73, 73, 73]),
    ("136_14", [16, 73]), ("111_15", [7, 73, 73]),
])
def test_archived_explicit_area_shapes(warning, lengths):
    msg = NavwarnMessage.from_text("", (DATA_DIR / f"navarea_xix_{warning}.txt").read_text(encoding="utf-8"))
    shapes = [shape(f["geometry"]) for f in msg.to_geojson_features()]
    assert all(g.geom_type == "Polygon" and g.is_valid for g in shapes)
    assert [len(g.exterior.coords) for g in shapes] == lengths


def test_two_endpoint_coastlines_do_not_become_degenerate_polygons():
    archive = pathlib.Path(__file__).resolve().parents[1] / "history/2022/navwarns/NAVAREA_XIX_12_22_grp1.json"
    msg = NavwarnMessage.from_text("", json.loads(archive.read_text())["properties"]["body"])
    first, *others = msg.to_geojson_features()
    assert first["geometry"]["type"] == "Polygon" and shape(first["geometry"]).is_valid
    assert "Area A: coastal edges approximated" in first["properties"]["geometry_inference"]
    assert len(others) == 5
    for label, feat in zip("BCDEF", others):
        assert feat["geometry"]["type"] == "LineString"
        assert len(feat["geometry"]["coordinates"]) == 2
        assert f"Area {label}: two endpoints only" in feat["properties"]["geometry_inference"]


def test_avoidance_radius_applies_to_each_named_site():
    body = """AVOID TRAWLING TO PROTECT FISHING EQUIPMENT AND CABLE EQUIPMENT WITHIN 500M OF THE FOLLOWING:
RAET: 58-23,18N 009-4,52E
LARVIKFJORD: 58-46,81N 010-3,85E
WHALER DEPTH: 58-59,59N 010-39,87E"""
    msg = NavwarnMessage.from_text("", body)
    parts = msg.to_geojson_features()
    assert len(parts) == len(msg.coordinates) == 3
    for f, (lat, lon) in zip(parts, msg.coordinates):
        assert f["geometry"]["type"] == "Polygon"
        for x, y in f["geometry"]["coordinates"][0]:
            delta = math.hypot((x - lon) * math.cos(math.radians(lat)), y - lat)
            assert math.radians(delta) * 6371008.8 == pytest.approx(500, abs=1)
    assert NavwarnMessage.from_text("", body.replace("AVOID TRAWLING", "CABLE RUN")).geometry != "geometrycollection"


@pytest.mark.parametrize("as_supplied", [False, True])
def test_navarea_xix_128_26_approximate_coastal_edge(as_supplied):
    archive = pathlib.Path(__file__).resolve().parents[1] / "history/2026/navwarns/NAVAREA_XIX_128_26.json"
    body = json.loads(archive.read_text())["properties"]["body"]
    if as_supplied:
        body = body.upper().replace("WITHIN.", "WITH IN.")
    msg, = parse_navwarns(body)
    feature, = msg.to_geojson_features()
    assert len(msg.coordinates) == 13
    assert feature["geometry"] == {
        "type": "Polygon",
        "coordinates": [[[lon, lat] for lat, lon in [*msg.coordinates, msg.coordinates[0]]]],
    }
    assert shape(feature["geometry"]).is_valid
    note = feature["properties"]["geometry_approximation"].upper()
    assert "69-38.8N 033-06.0E TO 69-44.5N 033-05.0E" in note
    assert "STRAIGHT SEGMENT" in note
    assert "invalid_geometries" not in feature["properties"]


def test_navarea_xix_100_19_spaced_longitude_and_repeated_labels():
    archive = pathlib.Path(__file__).resolve().parents[1] / "history/2019/navwarns/NAVAREA_XIX_100_19.json"
    msg, = parse_navwarns(json.loads(archive.read_text())["properties"]["body"])
    feature, = msg.to_geojson_features()
    expected = [
        [16 + 1.2 / 60, 69 + 17.7 / 60], [15 + 43 / 60, 69 + 21 / 60],
        [15 + 25 / 60, 69 + 59 / 60], [14 + 38 / 60, 69 + 57 / 60],
        [14 + 13 / 60, 70 + 33 / 60], [16 + 28 / 60, 70 + 42 / 60],
        [16 + 38 / 60, 70 + 4 / 60], [15 + 54 / 60, 70], [16 + 15 / 60, 69 + 23 / 60],
    ]
    assert feature["geometry"] == {"type": "Polygon", "coordinates": [[*expected, expected[0]]]}
    assert shape(feature["geometry"]).is_valid
    assert "invalid_geometries" not in feature["properties"]


def test_navarea_xix_38_23_hotel_lima_boundaries():
    msg, = parse_navwarns((DATA_DIR / "navarea_xix_38_23.txt").read_text(encoding="utf-8"))
    features = msg.to_geojson_features()
    assert len(features) == 4 and len(msg.coordinates) == 21
    for feat, (start, end) in zip(features, [(0, 5), (5, 11), (11, 15), (15, 21)]):
        vertices = msg.coordinates[start:end]
        assert feat["geometry"] == {
            "type": "Polygon", "coordinates": [[[lon, lat] for lat, lon in [*vertices, vertices[0]]]],
        }
        assert shape(feat["geometry"]).is_valid
        assert "invalid_geometries" not in feat["properties"]
    assert msg.geojson_geometry() == {"type": "GeometryCollection", "geometries": [f["geometry"] for f in features]}


def test_navarea_xix_58_26_period_after_first_named_area():
    msg, = parse_navwarns("""NAVAREA XIX 58/26
MARITIME TRAFFIC IS REQUESTED TO BE AWARE OF THE FOLLOWING DANGER AREAS
DANGER AREA SEA NOVEMBER.
A. 69-01.00N 015-30.00E
B. 69-06.00N 014-54.00E
C. 68-59.00N 014-15.00E
D. 69-12.05N 013-22.51E
E. 70-07.00N 013-35.00E
F. 70-23.00N 014-04.00E
G. 70-02.00N 016-42.00E
H. 69-41.00N 015-54.00E
I. 69-25.00N 015-28.00E
J. 69-11.00N 015-51.00E
DANGER AREA SEA ECHO
A. 69-39.03N 013-28.80E
B. 70-07.00N 013-35.00E
C. 70-23.00N 014-04.00E
D. 70-02.00N 016-42.00E
E. 69-41.00N 015-54.00E
F. 69-25.00N 015-28.00E
DANGER AREA SEA TANGO-SIERRA
A. 69-09.00N 016-45.10E
B. 69-09.00N 016-15.10E
C. 69-33.20N 016-15.10E
D. 69-35.00N 016-04.00E
E. 69-55.00N 016-43.00E
F. 69-44.00N 017-28.00E
G. 69-25.80N 016-49.00E
H. 69-17.00N 016-51.00E""")
    features = msg.to_geojson_features()
    assert len(features) == 3
    for feat, vertices in zip(features, (msg.coordinates[:10], msg.coordinates[10:16], msg.coordinates[16:])):
        assert feat["geometry"] == {
            "type": "Polygon", "coordinates": [[[lon, lat] for lat, lon in [*vertices, vertices[0]]]],
        }
        assert shape(feat["geometry"]).is_valid
        assert "invalid_geometries" not in feat["properties"]


def test_navarea_xix_21_23_vortex_outer_prefix_coordinates():
    msg, = parse_navwarns("""NAVAREA XIX 21/23

 ANDOYA SPACE WILL CONDUCT LAUNCH OPERATIONS DAILY IN PERIOND 1600 TO 2300 UTC FROM 17 TO 26 MAR
 MARITIME TRAFFIC IS REQUESTED TO BE AWARE OF AND AVOID FOLLOWING HAZARD AREA

 VORTEX OUTER
 N72-04.1 E014-25.4
 N71-48.5 E015-05.4
 N71-01.8 E015-36.5
 N70-03.6 E015-28.5
 N69-50.0 E014-35.1
 N70-23.9 E010-29.1
 N71-20.7 E009-37.5
 N71-41.7 E009-43.7
 N71-57.5 E010-40.7
 N72-09.9 E013-21.0""")
    feature, = msg.to_geojson_features()
    assert feature["geometry"]["type"] == "Polygon"
    ring, = feature["geometry"]["coordinates"]
    assert len(set(map(tuple, ring))) == 10 and len(ring) == 11
    assert ring[0] == ring[-1] == [14 + 25.4 / 60, 72 + 4.1 / 60]
    assert ring[-2] == [13 + 21 / 60, 72 + 9.9 / 60]
    assert shape(feature["geometry"]).is_valid
    assert "invalid_geometries" not in feature["properties"]
    assert "N72-04.1 E014-25.4" in feature["properties"]["body"]


def test_tango_sierra_and_november_preserve_source_boundaries():
    msg, = parse_navwarns("""IN THE PERIOD 4 MAY - 8 MAY 2026 (BETWEEN 20:00-03:00UTC) AND IN THE PERIOD 10 MAY - 14 MAY 2026 (BETWEEN 16:00-03:00UTC) THERE WILL BE MILITARY EXERCISE ACTIVITY/SHARPSHOOTING AROUND ANDOEYA AND SENJA. MARITIME TRAFFIC IS REQUIRED TO BE AWARE OF THE DANGER AREAS DURING THE ABOVE-MENTIONED PERIOD.
 TANGO-SIERRA
 69-55.00N 016-43.00E
 69-44.00N 017-28.00E
 69-35.00N 016-04.00E
 69-33.20N 016-15.10E
 69-25.80N 016-49.00E
 69-17.00N 016-51.00E
 69-09.00N 016-45.10E
 69-09.00N 016-15.10E
 NOVEMBER:
 69-01.00N 015-30.00E
 69-06.00N 014-54.00E
 68-59.00N 014-15.00E
 69-12.05N 013-22.51E
 70-07.00N 013-35.00E
 70-23.00N 014-04.00E
 70-02.00N 016-42.00E
 69-41.00N 015-54.00E
 69-25.00N 015-28.00E
 69-11.00N 015-51.00E""")
    tango, november = msg.to_geojson_features()
    assert len(msg.coordinates) == 18
    for feat, vertices in ((tango, msg.coordinates[:8]), (november, msg.coordinates[8:])):
        assert feat["geometry"] == {
            "type": "Polygon", "coordinates": [[[lon, lat] for lat, lon in [*vertices, vertices[0]]]],
        }
    assert not shape(tango["geometry"]).is_valid
    reason, = tango["properties"]["invalid_geometries"]
    assert "TANGO-SIERRA: Self-intersection" in reason
    assert shape(november["geometry"]).is_valid
    assert "invalid_geometries" not in november["properties"]
    combined = msg.to_geojson_feature()
    assert combined["geometry"]["geometries"] == [tango["geometry"], november["geometry"]]
    assert combined["properties"]["invalid_geometries"] == [reason]


def test_survey_perimeter_not_towed_cable_track():
    msg = NavwarnMessage.from_text("", """Survey vessel towing a cable in the area
delimited by the following positions:
A. 60-10N 005-10E
B. 60-20N 005-10E
C. 60-20N 005-20E""")
    geom, = [f["geometry"] for f in msg.to_geojson_features()]
    assert geom["type"] == "Polygon"
    assert geom["coordinates"][0] == [
        [5 + 10 / 60, 60 + 10 / 60], [5 + 10 / 60, 60 + 20 / 60],
        [5 + 20 / 60, 60 + 20 / 60], [5 + 10 / 60, 60 + 10 / 60],
    ]


def test_separate_named_perimeters_are_not_joined():
    body = """Avoid the following hazard areas:
AREA ONE
60-00N 005-00E 60-30N 005-00E 60-30N 005-30E
AREA TWO
62-00N 007-00E 62-30N 007-00E 62-30N 007-30E"""
    parts = NavwarnMessage.from_text("", body).to_geojson_features()
    assert [f["geometry"]["type"] for f in parts] == ["Polygon", "Polygon"]
    assert [f["geometry"]["coordinates"][0][0] for f in parts] == [[5, 60], [7, 62]]


def test_navarea_xix_17_18_numbered_hazard_areas():
    body = """NAVAREA XIX 17/18
NORSKEHAVET
SCIENTIFIC ROCKET LAUNCHING.
TWO SCIENTIFIC ROCKETS WILL BE LAUNCHED FROM ANDOYA SPACE CENTER IN THE PERIOD FROM MARCH 3RD
TO MARCH 19TH 2018. THE LAUNCHES WILL BE CONDUCTED BETWEEN 1800 AND 2200 LT. IN THE ANNOUNCED PERIOD
SEAGOING TRAFFIC IS REQUESTED TO BE AWARE OF THE FOLLOWING HAZARD AREAS
HAZARD AREA 1
DEFINED BY THE FOLLOWING COORDINATES
A. 69-17.5N - 016-00.5E
B. 69-20.0N - 015-48.7E
C. 69-38.9N - 014-55.1E
D. 69-52.5N - 014-56.0E
E. 69-59.2N - 015-57.0E
F. 69-49.6N - 016-29.8E
G. 69-22.5N - 016-09.0E
H. 69-17.9N - 016-02.6E
I.\u00a0 69-17.5N - 016-00.5E
HAZARD AREA 2
DEFINED BY THE FOLLOWING COORDINATES
A. 73-25.2N - 006-32.0E
B. 74-20.6N - 016-26.7E
C. 73-31.0N - 020-25.7E
D. 72-30.6N - 021-05.1E
E. 71-36.4N - 019-49.1E
F. 70-43.0N - 017-22.4E
G. 70-22.9N - 012-48.1E
H. 70-37.6N - 009-27.1E
I.\u00a0 71-20.4N - 006-49.6E
J.\u00a0 72-12.9N - 005-44.4E
K. 73-25.2N - 006-32.0E
PUBLISHED IN NORWEGIAN NOTICE TO MARINERS NO4 2018."""
    msg = NavwarnMessage.from_text("", body)
    first, second = [f["geometry"] for f in msg.to_geojson_features()]
    assert first["type"] == second["type"] == "Polygon"
    for geom, count, start in (
        (first, 9, [16 + 0.5 / 60, 69 + 17.5 / 60]),
        (second, 11, [6 + 32 / 60, 73 + 25.2 / 60]),
    ):
        ring, = geom["coordinates"]
        assert len(ring) == count
        assert ring[0] == ring[-1] == start


@pytest.mark.parametrize("intro", [
    "Cable laid between positions:",
    "Separate bridge inspections in the area at positions:",
    "Farm established within following 4 positions:",  # Only three were parsed.
])
def test_routes_sites_and_incomplete_boundaries_are_not_closed(intro):
    body = intro + " 60-10N 005-10E 60-20N 005-10E 60-20N 005-20E"
    assert NavwarnMessage.from_text("", body).geojson_geometry()["type"] == "LineString"


def test_navarea_xix_152_18_repeated_warning_exports_two_areas():
    warning = """NAVAREA XIX 152/18

ANDOEYA NORWAY
ONE SCIENTIFIC ROCKET WILL BE LAUNCHED FROM ANDOEYA SPACE CENTER ON ANDOEYA IN THE PERIOD FROM JANUARY 2ND TO JANUARY 17TH 2019.
THE LAUNCH WILL BE CONDUCTED BETWEEN 0700-1200 UTC, IN THE ANNOUNCED PERIOD.
MARITIME TRAFFIC IS REQUESTED TO BE AWARE OF THE FOLLOWING HAZARD AREAS:

AREA 1: AN AREA DEFINED BY THE FOLLOWING COORDINATES
1. 69-44.00N - 016-10.00E
2. 69-23.00N - 016-08.00E
3. 69-18.00N - 016-04.00E
4. 69-18.00N - 015-58.00E
5. 69-23.00N - 015-53.00E
6. 69-44.00N - 015-50.00E
7. 69-44.00N - 016-10.00E

AREA 2: AN AREA DEFINED BY THE FOLLOWING COORDINATES
1. 74-18.00N - 016-00.00E
2. 74-12.00N - 016-54.00E
3. 73-57.00N - 017-14.00E
4. 73-42.00N - 016-53.00E
5. 73-37.00N - 016-10.00E
6. 73-41.00N - 015-22.00E
7. 73-57.00N - 015-00.00E
8. 74-10.00N - 015-16.00E
9. 74-18.00N - 016-00.00E

SEE WWW.ANDOYASPACE.NO FOR DAILY UPDATES AND MAPS."""
    msg, = parse_navwarns(f"{warning} {warning}\n PREVIOUS HF WARNINGS ISSUED NAVAREA XIX 146/18")
    parts = [f["geometry"] for f in msg.to_geojson_features()]
    assert [part["type"] for part in parts] == ["Polygon", "Polygon"]
    for part, count, start in zip(parts, (7, 9), ([16 + 10 / 60, 69 + 44 / 60], [16, 74.3])):
        ring, = part["coordinates"]
        assert len(ring) == count
        assert ring[0] == ring[-1] == start


def test_navarea_xix_26_23_named_danger_areas():
    msg, = parse_navwarns(""" NAVAREA XIX 26/23
 NORWEGIAN SEA
 ANDOYA SPACE WILL CONDUCT LAUNCH OPERATIONS DAILY IN PERIOND 2045 TO 0400 UTC FROM 17 TO 26 MAR
 MARITIME TRAFFIC IS REQUESTED TO BE AWARE OF AND AVOID FOLLOWING HAZARD AREAS :

 DANGER AREA VORTEX INNER
 69-23.00N 016-03.50E
 69-18.20N 016-05.40E
 69-17.00N 015-59.40E
 69-19.30N 015-48.20E
 69-23.90N 015-50.40E

 DANGER AREA VORTEX OUTER\u00a0
 72-04.05N 014-25.35E
 71-48.45N 015-05.40E
 71-01.80N 015-36.45E
 70-03.60N 015-28.50E
 69-49.95N 014-35.10E
 70-23.85N 010-29.10E
 71-20.70N 009-37.50E
 71-41.70N 009-43.65E
 71-57.45N 010-40.65E
 72-09.90N 013-21.00E

 FOR STATUS UPDATES OR NEED FOR TRANSIT INSIDE THE AREAS VESSELS ARE REQUESTED TO CONTACT ANDOYA SPACE ON VHF CH 14 OR 16.
 IF OUTSIDE VHF RANGE OF LAUNCH SITE USE PHONE NO +47 7614 4426
 ANDOYA SPACE RANGE CONTROL WILL BE MANNED 3 HOURS PRIOR TO START OF ACTIVITIES
 FOR DAILY UPDATES AND MAPS SEE WWW.ANDOYASPACE.NO AND WWW.BARENTSWACH.NO FISKEINFO.

 2.CANCEL NAVAREA XIX 21/23""")
    inner, outer = [f["geometry"] for f in msg.to_geojson_features()]
    assert inner["type"] == outer["type"] == "Polygon"
    assert len(msg.coordinates) == 15
    for geom, vertices in ((inner, msg.coordinates[:5]), (outer, msg.coordinates[5:])):
        ring, = geom["coordinates"]
        assert ring == [[lon, lat] for lat, lon in [*vertices, vertices[0]]]
    assert msg.cancellations == ["NAVAREA XIX 21/23"]


def test_colon_labelled_sea_danger_areas():
    msg, = parse_navwarns("""DANGER AREA SEA UR:
 A: 68-59.33N 015-28.04E
 B: 69-13.36N 015-58.52E
 C: 70-53.82N 014-10.90E
 D: 70-41.62N 012-51.94E
 E: 68-59.33N 015-28.04E

 DANGER AREA SEA DR:
 A: 71-03.42N 015-12.97E
 B: 74-15.83N 009-52.26E
 C: 76-50.36N 003-23.81E
 D: 79-11.76N 006-04.25W
 E: 79-55.85N 010-21.89W
 F: 79-41.45N 011-34.90W
 G: 78-03.47N 004-13.39W
 H: 76-01.02N 002-00.03E
 I: 73-32.12N 007-12.24E
 J: 70-30.12N 011-37.50E
 K: 71-03.42N 015-12.97E""")
    ur, dr = [f["geometry"] for f in msg.to_geojson_features()]
    assert ur["type"] == dr["type"] == "Polygon"
    assert len(msg.coordinates) == 16
    for geom, vertices in ((ur, msg.coordinates[:5]), (dr, msg.coordinates[5:])):
        assert geom["coordinates"] == [[[lon, lat] for lat, lon in vertices]]


RECTANGLE_WARNING = """NAVAREA XIX 100/23
 NORWEGIAN SEA
 1. ROCKET FIRING EXERCISES FROM 11 TO 15  AUG  DAILY
 FROM 0500 TO 1800 UTC IN AREAS\u00a0 DANGEROUS TO NAVIGATION
 A 75-00N 020-00E
 B 75-00N 013-25E
 C 75-45N 013-25E
 D 75-45N 020-00E
 E 74-00N 015-00E
 F 74-00N 021-42E
 G 73-00N 021-42E
 H 73-00N 015-00E

 2. CANCEL THIS WARNINGS 151830 UTC AUG 2023"""


def test_navarea_xix_100_23_infers_two_rectangles():
    msg, = parse_navwarns(RECTANGLE_WARNING)
    north, south = msg.to_geojson_features()
    for feat, vertices in ((north, msg.coordinates[:4]), (south, msg.coordinates[4:])):
        assert feat["geometry"] == {
            "type": "Polygon", "coordinates": [[[lon, lat] for lat, lon in [*vertices, vertices[0]]]],
        }
        assert feat["properties"]["geometry_inference"] == "disjoint_rectangles_from_unmarked_vertex_list"
        reason, = feat["properties"]["invalid_geometries"]
        assert "Combined A-H boundary: Self-intersection" in reason


@pytest.mark.parametrize("old,new", [
    ("IN AREAS", "IN AREA"),
    (" E 74-", " D 74-"),
    ("B 75-00N", "B 75-01N"),
    ("74-00N", "75-15N"),  # Rectangles overlap.
])
def test_no_rectangle_inference_without_all_evidence(old, new):
    msg, = parse_navwarns(RECTANGLE_WARNING.replace(old, new))
    feature, = msg.to_geojson_features()
    assert "geometry_inference" not in feature["properties"]


def test_two_rectangles_with_a_valid_combined_ring_are_not_split():
    msg, = parse_navwarns("""IN AREAS DANGEROUS TO NAVIGATION
A 75-00N 013-25E
B 75-45N 013-25E
C 75-45N 020-00E
D 75-00N 020-00E
E 74-00N 021-42E
F 73-00N 021-42E
G 73-00N 015-00E
H 74-00N 015-00E""")
    feature, = msg.to_geojson_features()
    assert "geometry_inference" not in feature["properties"]


def test_navarea_xix_25_15_sector_and_boundary_with_invalid_vertex():
    msg, = parse_navwarns("""NAVAREA XIX 25/15
NORWEGIAN SEA
THE FOLLOWING TWO HAZARD AREAS:
HAZARD AREA 1 (INNER HAZARD AREA):
A SECTOR WITH ORIGIN IN THE LAUNCHER
COORDINATES 69-17.6N - 016-01.1E
TRUE BEARING: 300° – 020°.
SECTOR LENGTH: 3 NAUTICAL MILES

HAZARD AREA 2 (OUTER HAZARD AREA): AN AREA
WITHIN THE FOLLOWING COORDINATES:
1. 70-42.0N - 015-00.0E
2. 70-36.0N - 009-30.0E
3. 72-00.0N - 007-00.0E
4. 73-00.0N - 008-00.0E
5. 73-42.0N - 015-00.0E
6. 73-12.0E - 018-00.0E
7. 71-18.0N - 018-30.0E
8. 70-42.0N - 015-00.0E

NORWEGIAN NOTICE TO MARINERS 04/15 REEFERS.""")
    inner, outer = msg.to_geojson_features()
    assert outer["geometry"] == {"type": "Polygon", "coordinates": [[
        [15, 70.7], [9.5, 70.6], [7, 72], [8, 73], [15, 73.7], [18.5, 71.3], [15, 70.7],
    ]]}
    assert outer["properties"]["parse_issues"][0]["token"] == "6. 73-12.0E - 018-00.0E"
    reason, = outer["properties"]["invalid_geometries"]
    assert "HAZARD AREA 2" in reason and "6. 73-12.0E - 018-00.0E" in reason
    assert "invalid_geometries" not in inner["properties"]
    assert msg.to_geojson_feature()["properties"]["invalid_geometries"] == [reason]
    assert inner["geometry"]["type"] == "Polygon"
    ring, = inner["geometry"]["coordinates"]
    assert ring[0] == ring[-1] == [16 + 1.1 / 60, 69 + 17.6 / 60]
    lon, lat = ring[0]
    bearings = []
    for x, y in ring[1:-1]:
        east = (x - lon) * math.cos(math.radians(lat)) * 60
        north = (y - lat) * 60
        assert math.hypot(east, north) == pytest.approx(3, abs=0.01)
        bearings.append(math.degrees(math.atan2(east, north)))
    assert bearings == sorted(bearings)
    assert [bearings[0], bearings[-1]] == pytest.approx([-60, 20], abs=0.1)


def test_navarea_xix_12_20_lettered_vertices_form_one_area():
    msg = NavwarnMessage.from_text("", """NAVAREA XIX 12/20
NORWEGIAN SEA MISSILE FIRINGS
05 TO 07 FEB DAILY FROM 0300 TO 1700 UTC IN AREA

A. 66-00,0N - 003-00,0E
B. 66-00,0N - 006-00,0E
C. 67-00,0N - 006-00,0E
D. 67-00,0N - 003-00,0E""")
    feature, = msg.to_geojson_features()
    assert feature["geometry"] == {
        "type": "Polygon",
        "coordinates": [[[3, 66], [6, 66], [6, 67], [3, 67], [3, 66]]],
    }


def test_navarea_xix_79_19_keeps_incomplete_area_open():
    msg = NavwarnMessage.from_text("", """NAVAREA XIX 79/19
NORWEGIAN SEA
MISSILE AND ARTILLERY FIRINGS
14 TO 17 AUG DAILY FROM 0300 TO 1900 UTC IN AREAS

A.
67-25.0N - 003-55.0E
66-48.0N - 005-30.0E
66-02.0N - 004-10.0E
66-54.0N - 001-49.0E

B.
70-32.0N - 013-10.0E
71-31.0N - 013-42.0E
70-59.0N - 016-26.0E
70-16.0N - 014-59.0E

C.
72-00.0N - 003-00.0E
72-00.0N - 005-30.0E
71-30.0N - 005-30.0E
71-30.0N - 003.0-00E

D.
73-42.0N - 011-50.0E
73-55.0N - 013-40.0E
73-01.0N - 014-59.0E
72-49.0N - 013-09.0E""")
    parts = [f["geometry"] for f in msg.to_geojson_features()]
    assert [g["type"] for g in parts] == ["Polygon", "Polygon", "LineString", "Polygon"]
    assert parts[2]["coordinates"] == [[3, 72], [5.5, 72], [5.5, 71.5]]
    for i in (0, 1, 3):
        ring, = parts[i]["coordinates"]
        assert len(ring) == 5 and ring[0] == ring[-1]
    assert msg.geojson_geometry() == {"type": "GeometryCollection", "geometries": parts}
    assert [issue["token"] for issue in msg.parse_issues] == ["71-30.0N 003.0-00E"]
    features = msg.to_geojson_features()
    reason, = features[2]["properties"]["invalid_geometries"]
    assert reason.startswith("Area C:") and "lon:invalid_format" in reason
    assert all("invalid_geometries" not in features[i]["properties"] for i in (0, 1, 3))


@pytest.fixture(scope="module")
def message_body() -> str:
    return MESSAGE_FILE.read_text()


@pytest.fixture(scope="module")
def expected_geojson() -> dict:
    return json.loads(EXPECTED_FILE.read_text())


@pytest.fixture(scope="module")
def parsed_message(message_body) -> NavwarnMessage:
    return NavwarnMessage.from_text("", message_body)


# ---------------------------------------------------------------------------
# Group-level tests
# ---------------------------------------------------------------------------


def test_two_coordinate_groups_are_produced(message_body):
    """AREA 1 and AREA 2 must each form one group, not eight single-point groups."""
    groups = parse_coordinate_groups(message_body)
    assert len(groups) == 2, f"Expected 2 groups, got {len(groups)}: {groups}"


def test_each_group_has_four_vertices(message_body):
    """Each AREA block contains four labelled vertices (A–D)."""
    groups = parse_coordinate_groups(message_body)
    for i, group in enumerate(groups):
        assert (
            len(group) == 4
        ), f"Group {i} should have 4 vertices, got {len(group)}: {group}"


# ---------------------------------------------------------------------------
# Feature-level tests
# ---------------------------------------------------------------------------


def test_two_polygon_features_produced(parsed_message):
    """Output must be two GeoJSON features, one per area."""
    features = parsed_message.to_geojson_features()
    assert len(features) == 2, f"Expected 2 features, got {len(features)}"


def test_features_are_polygons(parsed_message):
    """Both features must have Polygon geometry, not Point."""
    for i, feat in enumerate(parsed_message.to_geojson_features()):
        geom = feat["geometry"]
        assert geom is not None, f"Feature {i} has null geometry"
        assert (
            geom["type"] == "Polygon"
        ), f"Feature {i} geometry should be Polygon, got {geom['type']}"


def test_polygons_are_closed(parsed_message):
    """GeoJSON polygon rings must start and end with the same coordinate."""
    for i, feat in enumerate(parsed_message.to_geojson_features()):
        ring = feat["geometry"]["coordinates"][0]
        assert (
            ring[0] == ring[-1]
        ), f"Feature {i} ring is not closed: first={ring[0]}, last={ring[-1]}"


# ---------------------------------------------------------------------------
# Coordinate accuracy tests (compared against expected GeoJSON)
# ---------------------------------------------------------------------------


def _coords_close(actual, expected, tol=1e-4) -> bool:
    """Return True when two [lon, lat] pairs are within *tol* degrees."""
    return math.isclose(actual[0], expected[0], abs_tol=tol) and math.isclose(
        actual[1], expected[1], abs_tol=tol
    )


def test_cancel_date_parsed_from_compact_utc_format(parsed_message):
    """'CANCEL THIS MESSAGE 301600UTC APR 26' must yield valid_until 2026-04-30T16:00:00+00:00.

    Regression for DDHHMM immediately followed by UTC (no space) not being parsed.
    """
    valid_until = parsed_message._compute_valid_until()
    assert (
        valid_until == "2026-04-30T16:00:00+00:00"
    ), f"expected 2026-04-30T16:00:00+00:00, got {valid_until!r}"


def test_polygon_coordinates_match_expected(parsed_message, expected_geojson):
    """Vertex coordinates must match the expected GeoJSON within 1e-4 degrees."""
    actual_features = parsed_message.to_geojson_features()
    expected_features = expected_geojson["features"]

    assert len(actual_features) == len(
        expected_features
    ), f"Feature count mismatch: {len(actual_features)} != {len(expected_features)}"

    for feat_idx, (actual_feat, expected_feat) in enumerate(
        zip(actual_features, expected_features)
    ):
        actual_ring = actual_feat["geometry"]["coordinates"][0]
        expected_ring = expected_feat["geometry"]["coordinates"][0]

        # Compare all vertices (including the closing repeated point)
        assert len(actual_ring) == len(
            expected_ring
        ), f"Feature {feat_idx}: ring length {len(actual_ring)} != {len(expected_ring)}"

        for v_idx, (actual_v, expected_v) in enumerate(zip(actual_ring, expected_ring)):
            assert _coords_close(actual_v, expected_v), (
                f"Feature {feat_idx}, vertex {v_idx}: "
                f"got {actual_v}, expected {expected_v}"
            )
