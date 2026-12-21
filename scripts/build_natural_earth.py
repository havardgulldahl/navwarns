"""Build the polar basemap from Natural Earth's public-domain 1:10m land."""

from pathlib import Path

import requests
from shapely import box, from_geojson, get_parts, set_precision, to_geojson, union_all

SOURCE = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_10m_land.geojson"
OUTPUT = Path(__file__).resolve().parents[1] / "docs" / "natural_earth.geojson"


def main():
    response = requests.get(SOURCE, timeout=60)
    response.raise_for_status()
    # Clip beyond the corners of the polar map, not at the warning latitude cutoff.
    extent = box(-180, 20, 180, 90)
    features = get_parts(from_geojson(response.content))
    land = union_all([feature.intersection(extent) for feature in features])
    # Keep long edges curved when Leaflet projects the vertices.
    land = set_precision(land.simplify(0.01).segmentize(0.5), 0.0001)
    OUTPUT.write_text(to_geojson(land) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
