"""Reconcile stored warning features before filtering or publishing collections.

Pass source directories first, then (optionally) published files after --outputs.
Only source bulletins supply cross-cancellation evidence.
"""

import argparse
import json
from pathlib import Path
from feature_json import feature_json

from build_archives import (
    apply_cancellation_metadata,
    cancellation_index,
    xml_cancellation_index,
)


def features(data):
    if isinstance(data, dict):
        if data.get("type") not in {"Feature", "FeatureCollection"}:
            return
        items = [data] if data["type"] == "Feature" else data.get("features")
        if isinstance(items, list):
            for f in items:
                if (isinstance(f, dict) and f.get("type") == "Feature"
                        and isinstance(f.get("properties"), dict)):
                    yield f


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", nargs="+", type=Path)
    parser.add_argument("--outputs", nargs="*", type=Path, default=[])
    args = parser.parse_args()
    paths = sorted({path for root in args.sources for path in root.rglob("*.json")})
    xml_paths = set()
    for root in args.sources:
        if root.name.isdigit():
            xml_paths.update(root.parent.glob(f"broadcast-warn*msgYear={root.name}&output=xml.xml"))
        else:
            xml_paths.update(root.glob("broadcast-warn*output=xml.xml"))
    xml = xml_cancellation_index(sorted(xml_paths))
    index = cancellation_index(
        (f for path in paths for f in features(json.loads(path.read_bytes()))), xml
    )
    updated = 0
    for path in paths + args.outputs:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
        changed = False
        for f in features(data):
            p = f["properties"]
            before = p.copy()
            apply_cancellation_metadata(f, index, xml)
            changed |= p != before
        if changed:
            if data["type"] == "Feature":
                result = feature_json(data)
            else:
                indent = text.index('"') - 2 if text.startswith("{\n") else None
                result = json.dumps(data, ensure_ascii=False, indent=indent)
                if text.endswith("\n"):
                    result += "\n"
            path.write_text(result, encoding="utf-8")
            updated += 1
    print(f"Updated cancellation metadata in {updated} files.")


if __name__ == "__main__":
    main()
