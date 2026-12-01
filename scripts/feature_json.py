"""On-disk JSON format for generated warning features."""

import json


def feature_json(feature: dict) -> str:
    return json.dumps(feature, ensure_ascii=False, indent=2) + "\n"
