"""On-disk JSON format for generated warning features."""

import json
from typing import TextIO


def feature_json(feature: dict) -> str:
    return json.dumps(feature, ensure_ascii=False, indent=2) + "\n"


def dump_collection(collection: dict, stream: TextIO) -> None:
    """Compact published warnings without changing the source features."""
    features = []
    for feature in collection["features"]:
        props = feature.get("properties")
        if isinstance(props, dict):
            feature = {**feature, "properties": {
                key: value for key, value in props.items()
                if value is not None and value != []
            }}
        features.append(feature)
    json.dump({**collection, "features": features}, stream,
              ensure_ascii=False, separators=(",", ":"))
