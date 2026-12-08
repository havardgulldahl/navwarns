import math
from datetime import datetime
import pytest

from scripts.parser import (
    parse_navwarns,
    parse_dtg,
    parse_msg_id,
    parse_coordinates,
    parse_coordinates_with_metadata,
    parse_coordinate_groups,
    parse_cancellations,
    classify_hazard,
    classify_category,
    coord_to_decimal,
    NavwarnMessage,
)

SAMPLE_TEXT = """
192359Z AUG 25
HYDROARC 136/25(15).
BAFFIN BAY.
CANADA.
DNC 28.
1. DERELICT M/V TIBERBORG ADRIFT IN
   VICINITY 71-45.10N 070-28.20W AT 192300Z AUG.
2. CANCEL HYDROARC 134/25.
3. CANCEL THIS MSG 222359Z AUG 25.
"""


def test_survey_with_mixed_minute_separators():
    msg = NavwarnMessage.from_text("", "SURVEY POSITIONS:\n66-26,0N 008 10,0E\n"
                                   "66 15,0N 008 41,0E\n66 00,0N 008 15,0E\n66 07,0N 007 53,0E")
    geometry = msg.to_geojson_feature()["geometry"]
    assert geometry["type"] == "LineString"
    assert geometry["coordinates"] == [[8+10/60, 66+26/60], [8+41/60, 66.25],
                                      [8.25, 66], [7+53/60, 66+7/60]]


def test_anchorage_points_are_not_area_vertices():
    body = ("DANGER AREA:\nA. N69-00 E015-00\nB. N69-30E015-00\nC. N69-30 E015-30\n"
            "D. N69-00 E015-00\nSHIPS ANCHORED ON THE FOLLOWING POSITIONS:\n"
            "A. N68-15 E15°30\nB. N68-30 E15°45")
    msg = NavwarnMessage.from_text("", body)
    parts = [f["geometry"] for f in msg.to_geojson_features()]
    assert parts == msg.to_geojson_feature()["geometry"]["geometries"]
    assert parts == [{"type": "Polygon", "coordinates": [[[15,69],[15,69.5],[15.5,69.5],[15,69]]]},
                     {"type": "Point", "coordinates": [15.5,68.25]},
                     {"type": "Point", "coordinates": [15.75,68.5]}]


def test_numbered_sector_and_numbered_perimeter():
    msg = NavwarnMessage.from_text("", "DANGER AREA 1:\nA SECTOR WITH ORIGO IN COORDINATE: N69-00 E16-00\n"
                                   "HEADING 315-340 DEGREES. SECTOR LENGTH 6.1NM\nDANGER AREA 2:\n"
                                   "1.N70-00 E015-00\n2.N70-00 E015-30\n3.N70-30 E015-30")
    sector, boundary = [f["geometry"]["coordinates"][0] for f in msg.to_geojson_features()]
    assert sector[0] == sector[-1] == [16, 69]
    assert len(sector) > 4
    assert boundary == [[15,70],[15.5,70],[15.5,70.5],[15,70]]


def test_dated_lat_lon_ranges_describe_separate_rectangles():
    body = ("A. 02 FEB IN AREA BETWEEN\n10-55S 11-00S AND 036-15W 036-25W.\n"
            "B. 03 FEB IN AREA BETWEEN\n10-30S 10-40S AND 034-50w 035-00W.")
    parts = NavwarnMessage.from_text("", body).to_geojson_features()
    assert len(parts) == 2
    for part, ys, xs in zip(parts, [{-10-55/60,-11},{-10.5,-10-40/60}],
                            [{-36.25,-36-25/60},{-34-50/60,-35}]):
        assert part["geometry"]["type"] == "Polygon"
        assert set(map(tuple, part["geometry"]["coordinates"][0])) == {(x,y) for x in xs for y in ys}


def test_incomplete_prefixed_perimeter_remains_open_and_flagged():
    msg = NavwarnMessage.from_text("", "STAY OUTSIDE THE FOLLOWING COORDINATES:\n"
                                   "A. N69-00 E015-00\nB. N69-20 E015-30\n"
                                   "C. N69-40 E016-00\nD. N70-XX E016-10")
    feature, = msg.to_geojson_features()
    assert feature["geometry"]["type"] == "LineString"
    assert len(feature["geometry"]["coordinates"]) == 3
    assert "D. N70-XX" in feature["properties"]["invalid_geometries"][0]


@pytest.mark.parametrize("intro", [
    "STAY OUTSIDE THE FOLLOWING DANGER AREA:",
    "STAY OUTSIDE THE FOLLOWING DANGER AREA\nDURING THE ANNOUNCED TIME PERIODS:",
])
def test_lettered_danger_area_is_one_polygon(intro):
    msg = NavwarnMessage.from_text("", f"""{intro}
A. 69-00N 015-00E
B. 69-30N 015-00E
C. 69-30N 015-30E
D. 69-00N 015-00E""")
    feature, = msg.to_geojson_features()
    assert feature["geometry"] == {
        "type": "Polygon",
        "coordinates": [[[15, 69], [15, 69.5], [15.5, 69.5], [15, 69]]],
    }


def test_lettered_danger_area_with_spaced_hemispheres_is_one_polygon():
    msg = NavwarnMessage.from_text("", """STAY OUTSIDE THE FOLLOWING DANGER AREA
DURING THE ANNOUNCED TIME PERIODS:
A. 69-01,8 N 015-29,7 E
B. 69-03,5 N 014-32,0 E
C. 69-29,0 N 014-32,0 E
D. 69-29,0 N 015-45,5 E
E. 69-11,6 N 015-49,6 E
F. 69-01,8 N 015-29,7 E""")
    feature, = msg.to_geojson_features()
    assert feature["geometry"]["type"] == "Polygon"
    assert len(feature["geometry"]["coordinates"][0]) == 6
    assert feature["geometry"]["coordinates"][0][0] == pytest.approx([15.495, 69.03])
    assert feature["geometry"]["coordinates"][0][-1] == pytest.approx([15.495, 69.03])


MULTI_MESSAGE_TEXT = """
192359Z AUG 25
HYDROARC 136/25(15).
DERELICT OBJECT 60-10.00N 045-30.00W.
202359Z AUG 25
HYDROARC 137/25.
ROCKET LAUNCH HAZARDOUS OPERATIONS 10-10.00N 020-20.00E.
"""

SAMPLE_95_18 = """
    NAVAREA XIII 95/18 
TATARSKIY PROLIV SEA OF OKHOTSK AND KURIL'SKIYE OSTROVA 
CHARTS RUS 62076 62009 61018 61019 
1. CABLE LAID ALONG LINE 49-03.8N 140-18.7E 49-03.7N 140-18.8E 
49-03.7N 140-18.9E 49-03.7N 140-19.2E 49-03.9N 140-21.1E 
49-03.5N 140-26.9E 49-03.5N 140-30.5E 49-02.2N 140-51.1E 
49-01.8N 141-50.1E 49-02.6N 142-01.5E 49-02.6N 142-01.6E 
46-51.1N 143-10.2E 46-52.0N 143-12.0E 46-56.5N 143-23.0E 
46-56.5N 143-33.0E 46-49.0N 143-53.5E 46-38.5N 144-47.0E 
45-22.5N 147-00.0E 45-20.5N 147-45.0E 45-14.5N 147-51.5E 
45-13.6N 147-52.3E 45-14.2N 147-51.5E 45-19.0N 147-45.0E 
45-17.5N 147-37.0E 45-03.4N 147-10.5E 44-50.0N 147-00.0E 
44-32.5N 146-43.8E 44-05.3N 146-18.5E 44-03.4N 146-00.0E 
44-02.7N 145-53.3E 44-02.5N 145-51.7E 44-02.5N 145-53.5E 
44-02.5N 146-00.0E 44-00.0N 146-30.0E 43-54.3N 146-46.5E 
43-52.9N 146-47.0E 43-52.7N 146-48.1E 43-52.2N 146-48.3E 
CAUTION ADVISED 
2. CANCEL 47/18 AND THIS PARA
"""

SAMPLE_4_19 = """ NAVAREA XIII 4/19 
SEA OF OKHOTSK 
CHART RUS 62175 
1. DRILLING OPERATIONS UNTIL 31 DEC IN AREA BOUNDED BY 
51-14-23.13N 143-58-45.07E 51-24-38.52N 143-59-25.05E 
51-23-52.01N 144-27-33.61E 51-13-37.00N 144-26-47.38E 
2. CANCEL THIS MESSAGE 01 JAN 2020
"""

SAMPLE_16_19 = """
NAVAREA XIII 16/19 
SEA OF JAPAN 
CHART RUS 62012 
1. GUNNERY EXERCISES 28 FEB 01 MAR 0000 TO 0800 UTC 
IN AREA WITHIN 5 MILE RADIUS OF 45-32.0N 141-18.5E 
2. CANCEL THIS MESSAGE 010900 UTC MAR 19
"""


def test_parse_dtg():
    dtg = parse_dtg("192359Z AUG 25")
    assert isinstance(dtg, datetime)
    assert dtg.day == 19
    assert dtg.month == 8
    # Year may resolve ambiguously; ensure last two digits interpreted as 2025 or 2025-like
    assert dtg.year % 100 == 25
    assert dtg.hour == 23
    assert dtg.minute == 59


def test_parse_msg_id():
    body = "TEXT HYDROARC 136/25(15). MORE"
    assert parse_msg_id(body) == "HYDROARC 136/25(15)"


def test_coord_to_decimal_north_east():
    lat = coord_to_decimal("71-45.10N")
    lon = coord_to_decimal("070-28.20W")
    assert pytest.approx(lat, rel=1e-6) == 71 + 45.10 / 60
    assert pytest.approx(lon, rel=1e-6) == -(70 + 28.20 / 60)


def test_parse_coordinates():
    coords = parse_coordinates("COORDS 71-45.10N 070-28.20W AND 10-10.00S 020-20.00E")
    assert len(coords) == 2
    assert coords[0][0] > 0 and coords[0][1] < 0
    assert coords[1][0] < 0 and coords[1][1] > 0


def test_parse_cancellations():
    body = "CANCEL HYDROARC 134/25. ALSO CANCEL THIS MSG 222359Z AUG 25."
    cancels = parse_cancellations(body)
    assert "HYDROARC 134/25" in cancels
    assert "THIS MSG 222359Z AUG 25" in cancels
    assert len(cancels) == 2


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            "CANCEL 101/26,\n   102/26,\n   103/26.",
            ["101/26", "102/26", "103/26"],
        ),
        (
            "CANCEL 101/26,\n   102/26; AND 103/26.",
            ["101/26", "102/26", "103/26"],
        ),
        ("CANCEL 101/26.\n102/26, 103/26.", ["101/26"]),
        ("CANCEL 101/26,\n\n102/26, 103/26.", ["101/26"]),
        ("CANCEL 101/26,\n2. IN FORCE 102/26.\n103/26.", ["101/26"]),
        ("CANCEL 101/26,\nIN FORCE 102/26.\n103/26.", ["101/26"]),
        ("CANCEL 101/26=\n102/26.", ["101/26"]),
    ],
)
def test_parse_cancellation_continuation_boundaries(
    body: str, expected: list[str]
) -> None:
    """Only reference-only lines in a cancellation block are continuations."""
    assert parse_cancellations(body) == expected


def test_classify_hazard_derelict():
    assert classify_hazard("DERELICT BARGE ADRIFT") == "derelict vessel"


def test_classify_hazard_shoal():
    assert classify_hazard("NEW SHOAL REPORTED") == "shoals"


def test_classify_hazard_aid_outage():
    assert classify_hazard("RACON INOPERATIVE AND UNLIT") == "aid to navigation outage"


def test_classify_hazard_hazard_operations():
    assert (
        classify_hazard("ROCKET LAUNCH HAZARDOUS OPERATIONS") == "hazardous operations"
    )


def test_classify_hazard_scientific_mooring():
    assert classify_hazard("SCIENTIFIC MOORING DEPLOYED") == "scientific mooring"


def test_classify_hazard_chart():
    assert classify_hazard("ENC UPDATE CANCELLED FOR AREA") == "chart advisory"


def test_classify_hazard_general():
    assert classify_hazard("MISC INFO") == "general"


@pytest.mark.parametrize(("body", "category"), [
    ("1. Rig-list: CORRECT AT 0600. SHOAL BANK.", "Rig list"),
    ("Mooring for drilling rigs. See latest rig list.", "other"),
    ("SOUTHEASTERN BALTIC\nSHIPS EXERCISES", "military"),
    ("SHIPS EXERCISE CAUTION DURING SEARCH AND RESCUE EXERCISE", "other"),
    ("DISTRESS SIGNAL\nRECEIVED ON 406 MHZ", "Distress/SAR"),
    ("S/V OVERDUE. VESSELS REQUESTED TO KEEP A SHARP LOOKOUT.", "Distress/SAR"),
    ("MAN OVERBOARD DRILL", "other"),
    ("ICEBREAKING ASSISTANCE SUSPENDED. REPORT TO RESCUE SUBCENTER.", "navigation"),
    ("ADRIFT OBJECT. KEEP A SHARP LOOKOUT. REPORT TO RESCUE SUBCENTER.", "other"),
    ("ОГНИ НЕ ДЕЙСТВУЮТ", "navigation"),
    ("LIGHTBUOY IS MISSING.", "navigation"),
    ("DRIFTING VESSEL ON FIRE. CREW RESCUED.", "accident"),
    ("CANCEL PREVIOUS MSG, AIDS RESTORED.", "navigation"),
    ("HYDROGRAPHIC OPERATIONS IN PROGRESS", "Marine Operations"),
    ("GEOPHYSICAL SURVEY TOWING TWO CABLES", "Marine Operations"),
    ("ВОДОЛАЗНЫЕ РАБОТЫ", "Marine Operations"),
    ("DIVING OPERATIONS FOR CABLE REPAIR", "cable"),
    ("SPACE WEATHER. GPS MAY BE DISRUPTED.", "navigation"),
    ("1.ЗАПРЕТНЫЕ ПЛАВАНИЯ ВСЕХ СУДОВ 23 НОЯБ ПО 22 ДЕК", "navigation"),
    ("ЗАПРЕТНЫЙ ПЛАВАНИЯ\nВСЕХ СУДОВ", "navigation"),
    ("ПЛАВАНИЕ ЗАПРЕЩЕНО В РАЙОНЕ", "navigation"),
    ("ПЛАВАНИЕ ЗАПРЕЩЕНО. РАКЕТНЫЕ СТРЕЛЬБЫ.", "military"),
    ("ПЛАВАНИЕ НЕ ЗАПРЕЩЕНО", "other"),
])
def test_warning_topic_phrases(body, category):
    assert classify_category(classify_hazard(body))[0] == category


def test_classify_hazard_cable_en():
    assert classify_hazard("CABLE LAID ALONG LINE") == "cable"
    assert classify_hazard("PIPELINE CONSTRUCTION UNDERWAY") == "cable"
    assert classify_hazard("SUBSEA UMBILICAL INSTALLATION") == "cable"


def test_classify_hazard_cable_ru():
    assert classify_hazard("КАБЕЛЬ ПРОЛОЖЕН") == "cable"
    assert classify_hazard("ТРУБОПРОВОД") == "cable"


def test_classify_category_all_mappings():
    assert classify_category("firing_exercises") == ("military", "Firing Exercises")
    assert classify_category("hazardous operations") == (
        "military",
        "Hazardous Operations",
    )
    assert classify_category("derelict vessel") == ("accident", "Derelict Vessel")
    assert classify_category("cable") == ("cable", "Underwater Cable")
    assert classify_category("shoals") == ("navigation", "Shoals")
    assert classify_category("aid to navigation outage") == (
        "navigation",
        "Aid to Navigation Outage",
    )
    assert classify_category("chart advisory") == ("navigation", "Chart Advisory")
    assert classify_category("ice and icebergs") == ("navigation", "Ice and Icebergs")
    assert classify_category("scientific mooring") == ("other", "Scientific Mooring")
    assert classify_category("general") == ("other", "General Warning")


def test_classify_category_unknown_defaults_to_other():
    assert classify_category(None) == ("other", "General Warning")
    assert classify_category("unknown_type") == ("other", "General Warning")
    assert classify_category("") == ("other", "General Warning")


def test_to_geojson_feature_has_category_and_title():
    msg = NavwarnMessage.from_text(
        "010001Z JAN 26", "HYDROARC 1/26. CABLE LAID AT 70-00.00N 030-00.00E."
    )
    feat = msg.to_geojson_feature()
    assert feat["properties"]["category"] == "cable"
    assert feat["properties"]["title"] == "Underwater Cable"
    assert feat["properties"]["hazard_type"] == "cable"


def test_parse_navwarns_single_message():
    msgs = parse_navwarns(SAMPLE_TEXT)
    assert len(msgs) == 1
    m = msgs[0]
    assert isinstance(m, NavwarnMessage)
    assert m.msg_id == "HYDROARC 136/25(15)"
    assert len(m.coordinates) == 1
    lat, lon = m.coordinates[0]
    assert lat > 0 and lon < 0
    assert "HYDROARC 134/25" in m.cancellations
    assert any("THIS MSG" in c for c in m.cancellations)
    assert m.hazard_type == "derelict vessel"
    assert m.geometry == "point"
    assert m.radius is None


def test_parse_navwarns_multi_messages():
    msgs = parse_navwarns(MULTI_MESSAGE_TEXT)
    assert len(msgs) == 2
    ids = [m.msg_id for m in msgs]
    assert ids == ["HYDROARC 136/25", "HYDROARC 137/25"]
    hazards = [m.hazard_type for m in msgs]
    assert (
        hazards[0] == "general"
    )  # not matching specific keywords (DERELICT absent here)
    assert hazards[1] == "hazardous operations"
    assert len(msgs[0].coordinates) == 1
    assert len(msgs[1].coordinates) == 1
    assert msgs[0].geometry == "point"
    assert msgs[1].geometry == "point"


def test_empty_text_yields_no_messages():
    assert parse_navwarns("") == []


def test_coordinate_parsing_ignores_invalid():
    body = "BAD 99-99.99N 181-00.00E GOOD 10-10.00N 020-20.00E"
    coords = parse_coordinates(body)
    # Regex will match only valid formatted (degrees ranges not validated logically), so both might match.
    # Add an actually invalid format to ensure skip.
    body2 = "MIX 10-10.00N XX-10.00E"
    coords2 = parse_coordinates(body2)
    assert len(coords2) == 0


def test_german_navwarn_comma_decimal_coordinates_are_parsed():
    body = (
        "[Southern Baltic] GERMAN NAV WARN 434/26\n"
        "SOUTHERN BALTIC. NORTHEAST OF RUEGEN.\n"
        "EXPLOSIVES FOUND ALONG THE JOININGLINES:\n"
        "1. 54-48,6N 013-55,8E,\n"
        "54-54,6N 013-53,8E AND\n"
        "54-53,4N 013-47,3E.\n"
        "2. 54-35,3N 013-49,2E,\n"
        "54-28,3N 013-50,9E AND\n"
        "54-21,7N 013-51,0E.\n"
        "ANCHORING AND FISHING PROHIBITED WITHIN\n"
        "A RADIUS OF 100 METRES.\n"
        "CANCEL GERMAN NAV WARN 403/26"
    )

    msg = NavwarnMessage.from_text("030940Z AUG 26", body)

    assert msg.msg_id == "GERMAN NAV WARN 434/26"
    assert len(msg.coordinates) == 6
    assert msg.geometry == "linestring"

    feature = msg.to_geojson_feature()
    assert feature["geometry"] is not None
    assert feature["geometry"]["type"] == "LineString"


def test_german_navwarn_joining_lines_are_split_into_two_linestring_features():
    body = (
        "[Southern Baltic] GERMAN NAV WARN 434/26\n"
        "SOUTHERN BALTIC. NORTHEAST OF RUEGEN.\n"
        "EXPLOSIVES FOUND ALONG THE JOININGLINES:\n"
        "1. 54-48,6N 013-55,8E,\n"
        "54-54,6N 013-53,8E AND\n"
        "54-53,4N 013-47,3E.\n"
        "2. 54-35,3N 013-49,2E,\n"
        "54-28,3N 013-50,9E AND\n"
        "54-21,7N 013-51,0E.\n"
        "ANCHORING AND FISHING PROHIBITED WITHIN\n"
        "A RADIUS OF 100 METRES.\n"
        "CANCEL GERMAN NAV WARN 403/26"
    )

    msg = NavwarnMessage.from_text("030940Z AUG 26", body)
    features = msg.to_geojson_features()

    assert len(features) == 2
    assert features[0]["geometry"]["type"] == "LineString"
    assert features[1]["geometry"]["type"] == "LineString"
    assert features[0]["properties"]["parent_id"] == "GERMAN NAV WARN 434/26"
    assert features[1]["properties"]["parent_id"] == "GERMAN NAV WARN 434/26"


def test_german_navwarn_in_the_area_of_is_closed_polygon():
    body = (
        "[Southern Baltic] GERMAN NAV WARN 333/26\n"
        "WESTERN BALTIC. EAST OF RUEGEN.\n"
        "FROM 07. JUN 0600 TIL 10. JUN 1800\n"
        "IN THE AREA OF\n"
        "54-40N 013-55E\n"
        "54-40N 014-12E\n"
        "54-24N 014-12E\n"
        "54-24N 013-55E\n"
        "MARINERS KEEP WELL CLEAR OF EXERCISE AREA\n"
        "CANCEL THIS MESSAGE AT 102359 JUN"
    )

    msg = NavwarnMessage.from_text("020621Z JUN 26", body)

    assert msg.msg_id == "GERMAN NAV WARN 333/26"
    assert len(msg.coordinates) == 4
    assert msg.geometry == "polygon"

    feature = msg.to_geojson_feature()
    assert feature["geometry"] is not None
    assert feature["geometry"]["type"] == "Polygon"

    ring = feature["geometry"]["coordinates"][0]
    assert len(ring) == 5
    assert ring[0][0] == pytest.approx(ring[-1][0], abs=1e-6)
    assert ring[0][1] == pytest.approx(ring[-1][1], abs=1e-6)


def test_swedish_navwarn_unpadded_minutes_between_positions_is_linestring():
    body = (
        "[Sea of Åland and Archipelago Sea] SWEDISH NAV WARN 202/26\n"
        "SEA OF ÅLAND CABLELAYING\n"
        "\n"
        "CABLELAYING BETWEEN POSITIONS:\n"
        "60-5.40N 019-49.3E\n"
        "60-1.89N 018-51.1E\n"
        "\n"
        "WORK FROM VESSEL TELEPAATI CALLSIGN: OF 3100\n"
        "\n"
        "WIDE BERTH REQUESTED. MINIMUM CPA 0,5M\n"
        "SEE NTM 20469 FOR FURTHER INFO."
    )

    msg = NavwarnMessage.from_text("251356Z NOV 26", body)
    features = msg.to_geojson_features()

    assert msg.parse_issues == []
    assert len(features) == 1
    assert features[0]["geometry"]["type"] == "LineString"
    line = features[0]["geometry"]["coordinates"]
    assert line[0] == pytest.approx([19 + 49.3 / 60, 60 + 5.40 / 60])
    assert line[1] == pytest.approx([18 + 51.1 / 60, 60 + 1.89 / 60])


def test_unpadded_minutes_do_not_match_inside_malformed_tokens():
    # 47.35-5N and 71-11-3N are typos; their tails (35-5N, 11-3N) are not positions.
    body = (
        "CABLE OPERATIONS ALONG TRACKLINES:\n"
        "A. BETWEEN\n"
        "   46-51.9N 018-03.5W AND 47-00.5N 017-28.2W.\n"
        "B. JOINING\n"
        "   47-16.8N 016-53.6W, 47-23.4N 016-39.8W,\n"
        "   47.35-5N 016-27.9W.\n"
        "C. 71-11-3N 072-18.7E."
    )

    assert len(parse_coordinates(body)) == 4
    groups = parse_coordinate_groups(body)
    assert [len(group) for group in groups] == [2, 2]


def test_prip_buoy_outage_five_points_is_multipoint():
    header = "ПРИП АРХАНГЕЛЬСК 76/26 КАРТА 16019"
    body = (
        "КАНДАЛАКШСКИЙ ЗАЛИВ\n"
        "СВЕТЯЩИЕ БУИ ОТСУТСТВУЮТ НА ШТАТНЫХ МЕСТАХ\n"
        "1. ЮЖНЫЙ 66-17-42С 033-56-28В\n"
        "2. СЕВЕРНЫЙ 66-17-26С 033-52-58В\n"
        "3. ЮЖНЫЙ 66-17-43С 033-44-00В\n"
        "4. ЗАПАДНЫЙ 66-16-53С 033-46-10В\n"
        "5. ПРАВОЙ СТОРОНЫ 66-21-37С 033-43-53В=\n"
        "041600 МСК ГС-"
    )

    msg = NavwarnMessage.prip_from_text(header, body)

    assert len(msg.coordinates) == 5
    assert msg.geometry == "multipoint"
    feature = msg.to_geojson_feature()
    assert feature["geometry"]["type"] == "MultiPoint"
    assert len(feature["geometry"]["coordinates"]) == 5


def test_prip_buoy_outage_two_points_is_multipoint():
    header = "ПРИП АРХАНГЕЛЬСК 78/26 КАРТА 16030"
    body = (
        "ГОРЛО БЕЛОГО МОРЯ\n"
        "СВЕТЯЩИЕ БУИ ОТСУТСТВУЮТ НА ШТАТНЫХ МЕСТАХ\n"
        "1. КЕДОВСКИЙ СЕВЕРНЫЙ 66-33-15С 041-55-00В\n"
        "2. КЕДОВСКИЙ ЮЖНЫЙ 66-27-12С 041-44-15В=\n"
        "041600 МСК ГС-"
    )

    msg = NavwarnMessage.prip_from_text(header, body)

    assert len(msg.coordinates) == 2
    assert msg.geometry == "multipoint"
    feature = msg.to_geojson_feature()
    assert feature["geometry"]["type"] == "MultiPoint"
    assert len(feature["geometry"]["coordinates"]) == 2


def test_navwarnmessage_factory():
    body = "HYDROARC 200/25. MOORING AT 10-10.00N 020-20.00E. CANCEL HYDROARC 100/25."
    msg = NavwarnMessage.from_text("010001Z JAN 25", body)
    assert msg.msg_id == "HYDROARC 200/25"
    assert msg.hazard_type == "scientific mooring"
    assert msg.cancellations == ["HYDROARC 100/25"]
    assert msg.coordinates and pytest.approx(msg.coordinates[0][0]) == 10 + 10 / 60


def test_coord_to_decimal_invalid():
    assert coord_to_decimal("BAD") is None
    assert coord_to_decimal("1234N") is None


def test_parse_coordinates_autocorrects_single_deterministic_typo():
    body = (
        "AREA BOUNDED BY "
        "70-56-00N 032-04-58E, "
        "70-,10-00N 033-40-00E, "
        "69-54-00N 032-40-00E"
    )
    coords, issues, corrections, extracted = parse_coordinates_with_metadata(body)

    assert extracted == 3
    assert len(coords) == 3
    assert len(corrections) == 1
    assert corrections[0]["before"] == "70-,10-00N"
    assert corrections[0]["after"] == "70-10-00N"
    assert issues == []


def test_feature_properties_include_parse_metadata():
    body = (
        "NAVAREA XX 105/26 BARENTS SEA. "
        "AREA BOUNDED BY: "
        "70-56-00N 032-04-58E, "
        "70-,10-00N 033-40-00E, "
        "69-54-00N 032-40-00E."
    )
    msg = NavwarnMessage.from_text("010001Z JAN 26", body)
    feat = msg.to_geojson_feature()

    assert "coordinates_extracted" not in feat["properties"]
    assert "coordinates_validated" not in feat["properties"]
    assert "parse_issues" not in feat["properties"]
    assert "correction_applied" not in feat["properties"]
    assert len(feat["properties"]["corrections"]) == 1


def test_sample_95_18_metadata():
    msgs = parse_navwarns(SAMPLE_95_18)
    assert len(msgs) == 1
    m = msgs[0]
    assert m.msg_id == "NAVAREA XIII 95/18"
    assert len(m.coordinates) >= 10
    assert any(c.endswith("47/18") or c == "47/18" for c in m.cancellations)
    # Spot check first and last coordinate approx
    first_lat, first_lon = m.coordinates[0]
    last_lat, last_lon = m.coordinates[-1]
    assert pytest.approx(first_lat, rel=1e-4, abs=1e-4) == 49.0633
    assert pytest.approx(first_lon, rel=1e-4, abs=1e-4) == 140.3117
    assert pytest.approx(last_lat, rel=1e-4, abs=1e-4) == 43.8700
    assert pytest.approx(last_lon, rel=1e-4, abs=1e-4) == 146.8050
    assert m.geometry == "linestring"
    assert m.radius is None
    expected_coords_95_18 = [
        (49.0633, 140.3117),
        (49.0617, 140.3133),
        (49.0617, 140.3150),
        (49.0617, 140.3200),
        (49.0650, 140.3517),
        (49.0583, 140.4483),
        (49.0583, 140.5083),
        (49.0367, 140.8517),
        (49.0300, 141.8350),
        (49.0433, 142.0250),
        (49.0433, 142.0267),
        (46.8517, 143.1700),
        (46.8667, 143.2000),
        (46.9417, 143.3833),
        (46.9417, 143.5500),
        (46.8167, 143.8917),
        (46.6417, 144.7833),
        (45.3750, 147.0000),
        (45.3417, 147.7500),
        (45.2417, 147.8583),
        (45.2267, 147.8717),
        (45.2367, 147.8583),
        (45.3167, 147.7500),
        (45.2917, 147.6167),
        (45.0567, 147.1750),
        (44.8333, 147.0000),
        (44.5417, 146.7300),
        (44.0883, 146.3083),
        (44.0567, 146.0000),
        (44.0450, 145.8883),
        (44.0417, 145.8617),
        (44.0417, 145.8917),
        (44.0417, 146.0000),
        (44.0000, 146.5000),
        (43.9050, 146.7750),
        (43.8817, 146.7833),
        (43.8783, 146.8017),
        (43.8700, 146.8050),
    ]
    # Compare first n expected vs parsed (parsed may omit or include same length; ensure ordering consistency)
    for (exp_lat, exp_lon), (lat, lon) in zip(expected_coords_95_18, m.coordinates):
        assert pytest.approx(lat, rel=1e-4, abs=1e-4) == exp_lat
        assert pytest.approx(lon, rel=1e-4, abs=1e-4) == exp_lon


def test_sample_4_19_metadata():
    msgs = parse_navwarns(SAMPLE_4_19)
    assert len(msgs) == 1
    m = msgs[0]
    assert m.msg_id == "NAVAREA XIII 4/19"
    assert len(m.coordinates) == 4
    # Cancellation captured (allow either 2020 or truncated 20)
    assert any("2020" in c or c.endswith("20") for c in m.cancellations)
    assert m.geometry == "polygon"
    assert m.radius is None
    expected_4_19 = [
        (51.2398, 143.9792),
        (51.4107, 143.9903),
        (51.3978, 144.4593),
        (51.2269, 144.4465),
    ]
    assert len(m.coordinates) == len(expected_4_19)
    for (exp_lat, exp_lon), (lat, lon) in zip(expected_4_19, m.coordinates):
        assert pytest.approx(lat, rel=1e-4, abs=1e-4) == exp_lat
        assert pytest.approx(lon, rel=1e-4, abs=1e-4) == exp_lon


def test_sample_16_19_metadata():
    msgs = parse_navwarns(SAMPLE_16_19)
    assert len(msgs) == 1
    m = msgs[0]
    assert m.msg_id == "NAVAREA XIII 16/19"
    assert len(m.coordinates) == 1
    lat, lon = m.coordinates[0]
    assert pytest.approx(lat, rel=1e-4, abs=1e-4) == 45.5333
    assert pytest.approx(lon, rel=1e-4, abs=1e-4) == 141.3083
    assert any(
        "010900 UTC MAR 19" in c or "010900 UTC MAR" in c for c in m.cancellations
    )
    assert m.geometry == "circle"
    assert m.radius is not None and pytest.approx(m.radius) == 5
    lat_p, lon_p = m.coordinates[0]
    assert pytest.approx(lat_p, rel=1e-4, abs=1e-4) == 45.5333
    assert pytest.approx(lon_p, rel=1e-4, abs=1e-4) == 141.3083


def test_year_inference_samples():
    # Single message with HYDROARC id 136/25 -> 2025
    msgs = parse_navwarns(SAMPLE_TEXT)
    assert msgs[0].year == 2025
    # Multi-message block: both 2025
    multi = parse_navwarns(MULTI_MESSAGE_TEXT)
    assert [m.year for m in multi] == [2025, 2025]
    # NAVAREA XIII 95/18 -> 2018
    m95 = parse_navwarns(SAMPLE_95_18)[0]
    assert m95.year == 2018
    # NAVAREA XIII 4/19 -> 2019
    m4 = parse_navwarns(SAMPLE_4_19)[0]
    assert m4.year == 2019
    # NAVAREA XIII 16/19 -> 2019
    m16 = parse_navwarns(SAMPLE_16_19)[0]
    assert m16.year == 2019


if __name__ == "__main__":
    pytest.main([__file__])
