"""Build the polar basemap from Natural Earth's public-domain 1:10m data."""

import json
from pathlib import Path

import requests
from shapely import box, from_geojson, get_parts, make_valid, set_precision, to_geojson, union_all

SOURCE = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson"
OUTPUT = Path(__file__).resolve().parents[1] / "docs"
# Clip beyond the corners of the polar map, not at the warning latitude cutoff.
EXTENT = box(-180, 20, 180, 90)


def polar_geometry(name, tolerance):
    response = requests.get(f"{SOURCE}/ne_10m_{name}.geojson", timeout=60)
    response.raise_for_status()
    polygons = []
    for feature in get_parts(from_geojson(response.content)):
        if feature.bounds[3] < EXTENT.bounds[1]:
            continue
        # Some depth contours self-intersect; discard collapsed line remnants.
        valid = feature if feature.is_valid else make_valid(feature)
        for part in get_parts(get_parts(valid)):
            if part.geom_type == "Polygon":
                polygons.append(part.intersection(EXTENT))
    geometry = union_all(polygons)
    # Keep long edges curved when Leaflet projects the vertices.
    return set_precision(geometry.simplify(tolerance).segmentize(0.5), 0.0001)


def main():
    land = polar_geometry("land", 0.01)
    (OUTPUT / "natural_earth.geojson").write_text(to_geojson(land) + "\n", encoding="utf-8")

    bands = []
    for code, depth in zip("KJIHG", [200, 1000, 2000, 3000, 4000]):
        geometry = polar_geometry(f"bathymetry_{code}_{depth}", 0.04)
        bands.append({
            "type": "Feature",
            "properties": {"depth": depth},
            "geometry": json.loads(to_geojson(geometry)),
        })
    with (OUTPUT / "bathymetry.geojson").open("w", encoding="utf-8") as output:
        json.dump({"type": "FeatureCollection", "features": bands}, output, separators=(",", ":"))
        output.write("\n")


if __name__ == "__main__":
    main()
