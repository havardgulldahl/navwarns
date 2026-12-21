from shapely.geometry import LineString, Polygon, shape

from scripts.convert_boundaries import boundary, outlines


def test_clipping_does_not_draw_a_border_along_40_north():
    zone = Polygon([(5, 35), (15, 35), (15, 45), (5, 45)])
    feature = boundary("territorial", outlines(zone), "Test", "Territorial sea outline")
    lines = shape(feature["geometry"])
    assert lines.bounds == (5, 40, 15, 45)
    assert not lines.intersects(LineString([(6, 40), (14, 40)]))
    assert boundary("territorial", LineString([(5, 35), (15, 35)]), "Test", "Test") is None


def test_navarea_reaches_pole_without_display_seams():
    zone = Polygon([(125, 67), (179.99999, 67), (179.99999, 89), (125, 89)])
    lines = outlines(zone, navarea=True)
    assert lines.bounds[3] == 90
    assert not lines.intersects(LineString([(140, 80), (180, 80)]))
    assert not lines.intersects(LineString([(150, 88), (150, 90)]))


def test_disputed_parallel_retains_status_and_intermediate_vertices():
    feature = boundary("eez", LineString([(-150, 70), (-130, 70)]),
                       "Test", "Unsettled (maritime)", "2020-01-02Z")
    assert feature["properties"]["kind"] == "Unsettled (maritime)"
    assert feature["properties"]["date"] == "2020-01-02"
    assert (-140, 70) in shape(feature["geometry"]).coords
