#!/usr/bin/env python3
"""Reparse all cached Andøya OLX files and write one GeoJSON Feature per
unique (area_name, valid_from date) into history/<year>/navwarns/.

Run after upgrading parse_active_period to backfill correct valid_from /
valid_until into the archive GeoJSON files.

Usage:
    python scripts/rebuild_andoya_history.py [--dry-run]
    python scripts/rebuild_andoya_history.py --restore-missing [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import logging
import re
from pathlib import Path

from shapely.geometry import shape

try:
    from . import scraper_andoya  # type: ignore
    from .feature_json import feature_json
except ImportError:
    import importlib.util as _ilu
    from feature_json import feature_json

    _spec = _ilu.spec_from_file_location(
        "scraper_andoya", Path(__file__).resolve().parent / "scraper_andoya.py"
    )
    scraper_andoya = _ilu.module_from_spec(_spec)  # type: ignore
    assert _spec and _spec.loader
    _spec.loader.exec_module(scraper_andoya)  # type: ignore

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

HISTORY_DIR = Path("history")


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_")


def restore_missing_geometries(history_dir: Path, features, *, dry_run: bool = False) -> int:
    """Restore only unambiguous polygons with the same identifier and source text."""
    candidates = {}
    for feat in features:
        geom = feat.get("geometry")
        props = feat.get("properties") or {}
        if not geom or geom.get("type") != "Polygon" or not shape(geom).is_valid:
            logging.warning("Ignoring invalid OLEX polygon for %s", feat.get("id"))
            continue
        key = (feat.get("id"), props.get("body"))
        candidates.setdefault(key, {})[json.dumps(geom, sort_keys=True)] = geom

    restored = 0
    for path in sorted(history_dir.glob("*/navwarns/ANDOYA_*.json")):
        feat = json.loads(path.read_text(encoding="utf-8"))
        if feat.get("geometry") is not None:
            continue
        props = feat.get("properties") or {}
        matches = candidates.get((feat.get("id"), props.get("body")), {})
        if len(matches) != 1:
            logging.warning("Cannot restore %s: %d matching source polygons", path, len(matches))
            continue
        feat["geometry"] = next(iter(matches.values()))
        props["geometry_kind"] = "polygon"
        props["source"] = "BarentsWatch/Andoya"
        if not dry_run:
            path.write_text(feature_json(feat), encoding="utf-8")
        logging.info("%s %s", "Would restore" if dry_run else "Restored", path)
        restored += 1
    return restored


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--dry-run", action="store_true", help="print actions without writing"
    )
    ap.add_argument(
        "--restore-missing", action="store_true",
        help="restore missing geometries in existing records from matching OLEX snapshots",
    )
    args = ap.parse_args()

    olx_files = sorted(HISTORY_DIR.rglob("ANDOYA_*.olx"))
    logging.info("Found %d OLX files", len(olx_files))

    if args.restore_missing:
        features = (
            scraper_andoya.route_to_geojson_feature(route)
            for path in olx_files
            for route in scraper_andoya.parse_olx(path.read_text(encoding="latin-1"))
        )
        restored = restore_missing_geometries(HISTORY_DIR, features, dry_run=args.dry_run)
        logging.info("%s %d missing geometries", "Would restore" if args.dry_run else "Restored", restored)
        return

    # Collect unique features: (area_name, valid_from_date) → feature dict
    seen: dict[tuple[str, str], dict] = {}

    for olx_path in olx_files:
        text = olx_path.read_text(encoding="latin-1")
        routes = scraper_andoya.parse_olx(text)
        for route in routes:
            feat = scraper_andoya.route_to_geojson_feature(route)
            vf_date = feat["properties"]["valid_from"][:10]
            key = (route.area_name, vf_date)
            if key not in seen:
                seen[key] = feat

    logging.info("Found %d unique ANDOYA warnings", len(seen))

    written = 0
    for (area_name, vf_date), feat in sorted(seen.items(), key=lambda x: x[0]):
        year = vf_date[:4]
        out_dir = HISTORY_DIR / year / "navwarns"
        fname = f"ANDOYA_{_safe(area_name)}_{vf_date}.json"
        out_path = out_dir / fname

        if out_path.exists():
            logging.debug("Skipping existing %s", out_path)
            continue

        if args.dry_run:
            logging.info(
                "[dry-run] would write %s  valid_from=%s  valid_until=%s",
                out_path,
                feat["properties"]["valid_from"],
                feat["properties"]["valid_until"],
            )
        else:
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path.write_text(feature_json(feat), encoding="utf-8")
            logging.info("Wrote %s", out_path)
        written += 1

    logging.info(
        "%s %d file(s)",
        "Would write" if args.dry_run else "Wrote",
        written,
    )


if __name__ == "__main__":
    main()
