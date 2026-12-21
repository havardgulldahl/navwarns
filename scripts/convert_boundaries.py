"""Build the northern maritime overlays from Marine Regions and USCG GeoJSON."""

import json
from pathlib import Path

import requests
from shapely import LineString, MultiLineString, box, get_parts, set_precision
from shapely.geometry import mapping, shape

DOCS = Path(__file__).resolve().parents[1] / "docs"
WFS = "https://geo.vliz.be/geoserver/MarineRegions/wfs"
NAVAREA = (
    "https://services9.arcgis.com/Fr5UUTVwNRJlXAkf/arcgis/rest/services/"
    "NAVAREA - Global Navigation Warning Areas/FeatureServer/0/query"
)
NORTH = box(-180, 40, 180, 90)


def download(url, params):
    response = requests.get(url, params=params, timeout=120)
    response.raise_for_status()
    data = response.json()
    if not data.get("features") or data.get("exceededTransferLimit"):
        raise ValueError(f"Empty or incomplete response from {response.url}")
    return data["features"]


def marine_regions(layer):
    return download(WFS, {
        "service": "WFS", "version": "1.0.0", "request": "GetFeature",
        "typeName": f"MarineRegions:{layer}", "bbox": "-180,40,180,90,EPSG:4326",
        "outputFormat": "application/json",
    })


def outlines(geometry, navarea=False):
    # Extract lines before clipping so neither 40N nor the date line closes a zone.
    lines = []
    for ring in get_parts(geometry.boundary):
        points = []
        for lon, lat in ring.coords:
            # The USCG display polygons cap polar sectors at 89N instead of 90N.
            if navarea and lat >= 88.99999:
                lat = 90
            if points and ((lat == points[-1][1] == 90) or
                           (abs(lon) > 179.99998 and abs(points[-1][0]) > 179.99998)):
                if len(points) > 1:
                    lines.append(points)
                points = []
            points.append((lon, lat))
        if len(points) > 1:
            lines.append(points)
    return MultiLineString(lines)


def boundary(layer, geometry, name, kind, date=None):
    clipped = geometry.intersection(NORTH)
    lines = [line for line in get_parts(clipped) if isinstance(line, LineString) and not line.is_empty]
    if not lines:
        return None
    # Densify parallels before projection so long spans do not become chords.
    simplified = set_precision(MultiLineString(lines).simplify(0.005, preserve_topology=False), 0.0001)
    if simplified.is_empty:
        return None
    result = simplified.segmentize(0.5)
    properties = {"layer": layer, "name": name, "kind": kind}
    if date:
        properties["date"] = date[:10]
    return {"type": "Feature", "properties": properties, "geometry": mapping(result)}


def features():
    for source, layer in [("eez_boundaries", "eez"), ("ecs_boundaries", "shelf")]:
        for feature in marine_regions(source):
            props = feature["properties"]
            kind = props["line_type"]
            if "connection line" in kind.lower() or kind == "12 NM":
                continue
            group = "baselines" if "baseline" in kind.lower() else layer
            yield boundary(group, shape(feature["geometry"]), props["line_name"],
                           kind, props.get("doc_date"))

    for feature in marine_regions("eez_12nm"):
        yield boundary("territorial", outlines(shape(feature["geometry"])),
                       feature["properties"]["geoname"], "Territorial sea outline")

    land = shape(json.loads((DOCS / "natural_earth.geojson").read_text()))
    for feature in download(NAVAREA, {
        "where": "1=1", "outFields": "navarea,coordinator", "outSR": 4326, "f": "geojson",
    }):
        props = feature["properties"]
        lines = outlines(shape(feature["geometry"]), navarea=True)
        yield boundary("navarea", lines.difference(land), f"NAVAREA {props['navarea']}",
                       f"Coordinator: {props['coordinator']}")


if __name__ == "__main__":
    data = [feature for feature in features() if feature]
    with (DOCS / "maritime_boundaries.geojson").open("w", encoding="utf-8") as output:
        json.dump({"type": "FeatureCollection", "features": data}, output, separators=(",", ":"))
        output.write("\n")
