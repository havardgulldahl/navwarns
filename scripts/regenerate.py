#!/usr/bin/env python3
"""Re-parse all existing GeoJSON warning files using the current parser.

Reads the ``body`` (and ``raw_dtg``) text stored in previously generated
GeoJSON Feature files under ``current/navwarns/``, ``current/prips/``, and
``history/<year>/`` directories, re-parses them with the latest parser
routines, and overwrites the files with updated geometry and metadata.

After regeneration, rebuilds the archive GeoJSON files and manifest so
the webapp reflects the updated data.

This is useful after parser upgrades that improve coordinate extraction,
geometry classification, or hazard typing — the early-converted warnings
can be regenerated without re-downloading the original sources.

Usage:
    python -m scripts.regenerate [--dry-run] [--verbose]
    python scripts/regenerate.py  [--dry-run] [--verbose]
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from tempfile import TemporaryDirectory
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional

try:
    from . import parser as navparser  # type: ignore
    from . import build_archives  # type: ignore
    from .cleanup import recent_in_force, warning_id
    from .status_bulletins import published_features, recent_bulletin_refs
    from .feature_json import dump_collection, feature_json
except ImportError:  # running as a script
    import importlib.util
    import pathlib
    from status_bulletins import published_features, recent_bulletin_refs
    from cleanup import recent_in_force, warning_id
    from feature_json import dump_collection, feature_json

    this_dir = pathlib.Path(__file__).resolve().parent
    parser_path = this_dir / "parser.py"
    spec = importlib.util.spec_from_file_location("navparser", parser_path)
    navparser = importlib.util.module_from_spec(spec)  # type: ignore
    assert spec and spec.loader
    spec.loader.exec_module(navparser)  # type: ignore

    ba_path = this_dir / "build_archives.py"
    spec_ba = importlib.util.spec_from_file_location("build_archives", ba_path)
    build_archives = importlib.util.module_from_spec(spec_ba)  # type: ignore
    assert spec_ba and spec_ba.loader
    spec_ba.loader.exec_module(build_archives)  # type: ignore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)

CURRENT_DIR = Path("current")
NAVWARNS_DIR = CURRENT_DIR / "navwarns"
PRIPS_DIR = CURRENT_DIR / "prips"
HISTORY_DIR = Path("history")
CURRENT_GEOJSON_PATH = CURRENT_DIR / "navwarns.geojson"


# ---- helpers --------------------------------------------------------


def _load_feature(path: Path) -> Optional[dict]:
    """Load a JSON object containing a GeoJSON feature or collection."""
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError) as exc:
        logging.warning("Could not load %s: %s", path, exc)
        return None
    if not isinstance(data, dict):
        if isinstance(data, list) and path.parent.name in ("NAVAREAXIX", "NAVCO"):
            logging.info("Skipping raw API snapshot %s", path)
        else:
            logging.warning("Skipping %s: expected a GeoJSON object", path)
        return None
    return data


def _feature_filename(feat_id: str) -> str:
    """Derive a safe filename from a GeoJSON Feature id."""
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", feat_id)
    return f"{safe}.json"


def _write_feature(feat: dict, path: Path) -> None:
    """Write a GeoJSON Feature to *path*."""
    path.write_text(feature_json(feat), encoding="utf-8")


def _parse_iso_dtg(iso: Optional[str]) -> Optional[datetime]:
    """Parse an ISO-8601 datetime string, returning None on failure."""
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso)
    except (ValueError, TypeError):
        return None


def _preserve_cancellation(feature: dict, original: dict) -> None:
    props = feature["properties"]
    props.pop("summary", None)
    source = original.get("cancelled_by")
    if source and original.get("valid_until"):
        previous = build_archives._parse_iso_datetime(original["valid_until"])
        current = build_archives._parse_iso_datetime(props.get("valid_until"))
        if previous and (not current or previous <= current):
            props.update(cancelled_by=source, valid_until=original["valid_until"])


def _live_collection(features: List[dict], now: datetime) -> dict:
    unique = {}
    for feat in features:
        props = feat.get("properties") or {}
        key = (feat.get("id"), props.get("body"))
        unique.setdefault(key, feat)

    live = []
    cutoff = now - timedelta(days=90)
    confirmed = recent_in_force(CURRENT_DIR, cutoff, now)
    for feat in unique.values():
        for identity, day in recent_bulletin_refs(feat, cutoff, now).items():
            confirmed[identity] = max(day, confirmed.get(identity, ""))
    for feat in unique.values():
        props = feat.get("properties") or {}
        if warning_id(feat).startswith("ANDOYA_"):
            build_archives._apply_andoya_active_period(props)
        field = "valid_until" if props.get("valid_until") is not None else "valid_from"
        if props.get(field) is not None:
            stamp = build_archives._parse_iso_datetime(props[field])
            if stamp is None:
                logging.warning("Excluding %s from live map: invalid %s", feat.get("id"), field)
                continue
            if field == "valid_until" and stamp <= now:
                continue
            if field == "valid_from" and stamp <= cutoff and warning_id(feat) not in confirmed:
                continue
        live.append(feat)
    published = published_features(live)
    ids = {warning_id(f) for f in published if not (f.get("properties") or {}).get("valid_until")}
    return {
        "type": "FeatureCollection",
        "features": published,
        "confirmed_on": {key: confirmed[key] for key in sorted(ids & confirmed.keys())},
    }


def rebuild_current_geojson(*, dry_run: bool = False, now: Optional[datetime] = None) -> int:
    """Rebuild current/navwarns.geojson from current navwarn + PRIP features.

    Returns the number of features written (or that would be written for
    dry-run mode).
    """
    features: List[dict] = []
    source_paths: List[Path] = []
    if NAVWARNS_DIR.is_dir():
        source_paths.extend(sorted(NAVWARNS_DIR.glob("*.json")))
    if PRIPS_DIR.is_dir():
        source_paths.extend(sorted(PRIPS_DIR.glob("*.json")))

    if not source_paths:
        logging.warning("No current feature files; leaving the live map unchanged")
        return 0
    for path in source_paths:
        # A corrupt source must not replace the published map with a partial one.
        with path.open(encoding="utf-8") as stream:
            obj = json.load(stream)
        if not isinstance(obj, dict):
            continue
        items = obj.get("features") if obj.get("type") == "FeatureCollection" else [obj]
        if isinstance(items, list):
            features.extend(f for f in items if isinstance(f, dict) and f.get("type") == "Feature"
                            and (f.get("properties") is None or isinstance(f["properties"], dict)))

    build_archives._resolve_cross_cancellations([f for f in features if isinstance(f.get("properties"), dict)])
    collection = _live_collection(features, now if now is not None else datetime.now(timezone.utc))
    features = collection["features"]

    if dry_run:
        logging.info(
            "[dry-run] would write %s with %d features",
            CURRENT_GEOJSON_PATH,
            len(features),
        )
    else:
        CURRENT_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CURRENT_GEOJSON_PATH.with_suffix(".geojson.tmp")
        with tmp.open("w", encoding="utf-8") as f:
            dump_collection(collection, f)
        tmp.replace(CURRENT_GEOJSON_PATH)
        logging.info(
            "Wrote %s with %d features",
            CURRENT_GEOJSON_PATH,
            len(features),
        )

    return len(features)


# ---- regeneration logic ---------------------------------------------


def _family_id(feat: dict) -> Optional[str]:
    fid = feat.get("id")
    props = feat.get("properties")
    if feat.get("type") != "Feature" or not isinstance(fid, str) or not fid or not isinstance(props, dict):
        return None
    group = re.fullmatch(r"(.+)#grp\d+", fid)
    if group:
        return group[1] if props.get("parent_id") == group[1] else None
    return fid if not props.get("parent_id") and props.get("msg_id") in (None, fid) else None


def _family_batches(paths: Iterable[Path]) -> Iterator[tuple[Path, List[Path]]]:
    families: Dict[tuple[Path, str], List[Path]] = {}
    for path in sorted(paths):
        feat = _load_feature(path)
        if feat is not None and (parent := _family_id(feat)):
            families.setdefault((path.parent, parent), []).append(path)
        else:
            if feat is not None:
                logging.warning("Skipping %s: expected a Feature with consistent identity and properties", path)
            yield path, []
    for members in families.values():
        yield members[0], members


def _replace_family(path: Path, output_dir: Path, original: dict, features: List[dict],
                    members: Optional[List[Path]], dry_run: bool) -> List[Path]:
    parent = _family_id(original)
    if not parent or not features or any(_family_id(f) != parent for f in features):
        logging.warning("Not replacing %s: missing or inconsistent warning identity", path)
        return []
    outputs = [output_dir / _feature_filename(f["id"]) for f in features]
    if len(set(outputs)) != len(outputs) or any(p.name == "NOID.json" for p in outputs):
        logging.warning("Not replacing %s: ambiguous output filename", path)
        return []
    if members is None:
        members = [p for p in output_dir.glob("*.json")
                   if (feat := _load_feature(p)) is not None and _family_id(feat) == parent]
    existing = set(members)
    props = original["properties"]
    for p in existing:
        feat = _load_feature(p)
        if (p.parent != output_dir or p.is_symlink() or feat is None or _family_id(feat) != parent
                or any(feat["properties"].get(key) != props.get(key) for key in ("body", "source"))):
            logging.warning("Not replacing %s: conflicting family member %s", path, p)
            return []
    if any(p not in existing and (p.exists() or p.is_symlink()) for p in outputs):
        logging.warning("Not replacing %s: destination belongs to another warning", path)
        return []

    stale = existing.difference(outputs)
    if dry_run:
        for p in outputs:
            logging.info("[dry-run] would write %s", p)
        for p in sorted(stale):
            logging.info("[dry-run] would remove obsolete member %s", p)
        return outputs

    # Finish serializing every replacement before touching the published family.
    with TemporaryDirectory(dir=output_dir) as tmp:
        for f, p in zip(features, outputs):
            _preserve_cancellation(f, props)
            _write_feature(f, Path(tmp) / p.name)
        for p in outputs:
            (Path(tmp) / p.name).replace(p)
    for p in sorted(stale):
        p.unlink()
        logging.info("Removed obsolete member %s", p)
    return outputs


def regenerate_navwarn_file(
    path: Path,
    output_dir: Path,
    *,
    dry_run: bool = False,
    members: Optional[List[Path]] = None,
) -> List[Path]:
    """Re-parse a single navwarn feature file.

    Returns list of paths written (may be >1 for multi-group messages).
    Reconcile this warning's previously stored members with the new output.
    """
    feat = _load_feature(path)
    if feat is None:
        return []

    props = feat.get("properties", {})
    # Keep the FOIA export's geometry, original text, dates, and attribution together.
    if props.get("source") == "Kystverket FOIA":
        logging.info("Preserving Kystverket FOIA archive record %s", path)
        return []
    # OLEX route vertices aren't in the warning body. Older records lack a source tag.
    feature_id = feat.get("id")
    if props.get("source") == "BarentsWatch/Andoya" or (
        isinstance(feature_id, str) and feature_id.startswith("ANDOYA_")
    ):
        logging.info("Preserving OLEX-derived feature %s; skipping text regeneration", path)
        return []
    body: str = props.get("body", "")
    raw_dtg: str = props.get("raw_dtg", "")
    original_dtg_iso: Optional[str] = props.get("dtg")

    if not body:
        logging.debug("Skipping %s — no body text", path.name)
        return []

    # Re-parse with the current parser
    parse_body = body.upper() if props.get("source") == "kystverket-api" else body
    msg = navparser.NavwarnMessage.from_text(raw_dtg, parse_body)

    # Always prefer the original stored msg_id over whatever the parser
    # extracted from the body text.  The body often lacks the message's own
    # ID header, or worse, contains a *different* ID (e.g. from a "CANCEL
    # HYDROARC 37/10" reference) that the parser mistakenly picks up.
    # The stored msg_id / feature id is authoritative.
    # Use parent_id for group features to avoid accumulating #grp suffixes
    # on repeated runs (e.g. _grp1_grp1_grp1...).
    original_msg_id: Optional[str] = (
        props.get("parent_id") or props.get("msg_id") or feat.get("id")
    )
    if original_msg_id:
        # Strip any existing #grp suffix so to_geojson_features() can
        # re-derive clean group IDs from the base msg_id.
        original_msg_id = original_msg_id.split("#")[0]
        msg.msg_id = original_msg_id

    # Preserve the original dtg if the parser could not derive one
    if msg.dtg is None:
        msg.dtg = _parse_iso_dtg(original_dtg_iso)

    # Preserve year from original if parser couldn't derive it
    if msg.year is None and props.get("year"):
        try:
            msg.year = int(props["year"])
        except (ValueError, TypeError):
            pass

    # Merge cancellations: the original JSON may contain entries that came
    # from structured XML fields (cancelMsgNumber/cancelMsgYear) that the
    # body-text parser won't re-extract.  Merge any originals the parser
    # missed, preserving the new parser's results as the primary list.
    original_cancels: List[str] = props.get("cancellations") or []
    if original_cancels:
        existing = set(msg.cancellations)
        for oc in original_cancels:
            if oc and oc not in existing:
                msg.cancellations.append(oc)

    # Preserve structured cancel_date from XML if the parser
    # didn't derive one (body-text parsing can't recover it).
    if not msg.cancel_date and props.get("cancel_date"):
        msg.cancel_date = props["cancel_date"]

    # API features have one authoritative WKT geometry, not text-derived groups.
    new_feats: List[dict]
    if props.get("source") == "kystverket-api":
        new_feat = {**feat, **msg.to_geojson_feature()}
        new_feat["id"] = feat.get("id")
        generated_props = new_feat["properties"]
        new_feat["properties"] = {**props, **generated_props}
        corrections = list(props.get("corrections") or [])
        for correction in generated_props.get("corrections") or []:
            if correction not in corrections:
                corrections.append(correction)
        new_feat["properties"]["corrections"] = corrections
        for key in ("dtg", "raw_dtg", "valid_from", "valid_until", "body"):
            if props.get(key) is not None:
                new_feat["properties"][key] = props[key]
        api_area = (
            props.get("geometry_source") == "api-wkt"
            and navparser._api_multipoint_matches_published_area(parse_body, feat.get("geometry") or {})
        )
        if api_area:
            new_feat["properties"]["geometry_source"] = "parsed-text"
            new_feat["properties"]["source_geometry"] = feat["geometry"]
            logging.warning("Using published area boundary instead of API multipoint for %s", path)
        elif props.get("geometry_source") == "api-wkt" or (
            new_feat["geometry"] is None and feat.get("geometry") is not None
        ):
            if props.get("geometry_source") != "api-wkt":
                logging.warning(
                    "Preserving existing geometry for %s: re-parsing found none", path
                )
            new_feat["geometry"] = feat.get("geometry")
            for key in ("geometry_kind", "radius_nm"):
                if key in props:
                    new_feat["properties"][key] = props[key]
        new_feats = [new_feat]
    elif hasattr(msg, "to_geojson_features"):
        new_feats = msg.to_geojson_features()
    else:
        new_feats = [msg.to_geojson_feature()]

    return _replace_family(path, output_dir, feat, new_feats, members, dry_run)


def regenerate_prip_file(
    path: Path,
    output_dir: Path,
    *,
    dry_run: bool = False,
    members: Optional[List[Path]] = None,
) -> List[Path]:
    """Re-parse a single PRIP feature file.

    Returns list of paths written (may be >1 for multi-group messages).
    Reconcile this warning's previously stored members with the new output.
    """
    feat = _load_feature(path)
    if feat is None:
        return []

    props = feat.get("properties", {})
    body: str = props.get("body", "")
    raw_dtg: str = props.get("raw_dtg", "")
    original_dtg_iso: Optional[str] = props.get("dtg")

    if not body or not raw_dtg:
        logging.debug("Skipping %s — missing body or raw_dtg", path.name)
        return []

    # Re-parse with the current parser
    msg = navparser.NavwarnMessage.prip_from_text(raw_dtg, body)

    original_msg_id: Optional[str] = (
        props.get("parent_id") or props.get("msg_id") or feat.get("id")
    )
    if original_msg_id:
        original_msg_id = original_msg_id.split("#")[0]
        msg.msg_id = original_msg_id

    # Preserve the original dtg if the parser could not derive one
    if msg.dtg is None:
        msg.dtg = _parse_iso_dtg(original_dtg_iso)

    # Preserve year from original if parser couldn't derive it
    if msg.year is None and props.get("year"):
        try:
            msg.year = int(props["year"])
        except (ValueError, TypeError):
            pass

    original_cancels: List[str] = props.get("cancellations") or []
    if original_cancels:
        existing = set(msg.cancellations)
        for cancel in original_cancels:
            if cancel and cancel not in existing:
                msg.cancellations.append(cancel)

    if not msg.cancel_date and props.get("cancel_date"):
        msg.cancel_date = props["cancel_date"]

    new_feats: List[dict]
    if hasattr(msg, "to_geojson_features"):
        new_feats = msg.to_geojson_features()
    else:
        new_feats = [msg.to_geojson_feature()]

    return _replace_family(path, output_dir, feat, new_feats, members, dry_run)


def regenerate_history(
    *,
    dry_run: bool = False,
) -> Dict[str, int]:
    """Re-parse all historical JSON files under history/<year>/.

    Walks history/<year>/<area>/*.json and re-parses each feature
    using the current parser, updating geometry and metadata. Raw API
    snapshots and other non-feature JSON files are skipped.

    Returns a dict with counts of processed / written / skipped.
    """
    stats: Dict[str, int] = {
        "history_processed": 0,
        "history_written": 0,
        "history_skipped": 0,
    }
    if not HISTORY_DIR.is_dir():
        logging.info("No history directory found at %s", HISTORY_DIR)
        return stats

    for year_dir in sorted(HISTORY_DIR.iterdir()):
        if not year_dir.is_dir() or not year_dir.name.isdigit():
            continue
        for json_path, members in _family_batches(year_dir.rglob("*.json")):
            if not members:
                stats["history_skipped"] += 1
                continue

            stats["history_processed"] += 1
            output_dir = json_path.parent

            # Route PRIP files to the PRIP-specific handler
            is_prip = json_path.parent.name == "prips" or json_path.name.startswith(
                "PRIP_"
            )
            if is_prip:
                written = regenerate_prip_file(json_path, output_dir, dry_run=dry_run, members=members)
            else:
                written = regenerate_navwarn_file(
                    json_path, output_dir, dry_run=dry_run, members=members
                )
            if written:
                stats["history_written"] += len(written)
            else:
                stats["history_skipped"] += 1

    return stats


def regenerate_all(
    *,
    dry_run: bool = False,
) -> Dict[str, int]:
    """Walk all generated GeoJSON files and regenerate them.

    Returns a dict with counts of processed files per category.
    """
    stats: Dict[str, int] = {
        "navwarns_processed": 0,
        "navwarns_written": 0,
        "navwarns_skipped": 0,
        "prips_processed": 0,
        "prips_written": 0,
        "prips_skipped": 0,
    }

    for kind, directory, handler in (("navwarns", NAVWARNS_DIR, regenerate_navwarn_file),
                                     ("prips", PRIPS_DIR, regenerate_prip_file)):
        if not directory.is_dir():
            logging.info("No %s directory found at %s", kind, directory)
            continue
        for json_path, members in _family_batches(directory.glob("*.json")):
            if not members:
                stats[f"{kind}_skipped"] += 1
                continue
            stats[f"{kind}_processed"] += 1
            written = handler(json_path, directory, dry_run=dry_run, members=members)
            if written:
                stats[f"{kind}_written"] += len(written)
            else:
                stats[f"{kind}_skipped"] += 1

    # --- Historical archives (history/<year>/) -------------------------
    history_stats = regenerate_history(dry_run=dry_run)
    stats.update(history_stats)

    # --- Rebuild current/navwarns.geojson ------------------------------
    rebuild_current_geojson(dry_run=dry_run)
    # --- Copy current/navwarns.geojson to docs --------------------------
    docs_dir = Path("docs")
    docs_dir.mkdir(parents=True, exist_ok=True)
    docs_geojson_path = docs_dir / "navwarns.geojson"
    if dry_run:
        logging.info(
            "[dry-run] would copy %s to %s",
            CURRENT_GEOJSON_PATH,
            docs_geojson_path,
        )
    else:
        try:
            import shutil

            shutil.copy2(CURRENT_GEOJSON_PATH, docs_geojson_path)
            logging.info(
                "Copied %s to %s",
                CURRENT_GEOJSON_PATH,
                docs_geojson_path,
            )
        except OSError as exc:
            logging.warning(
                "Could not copy %s to %s: %s",
                CURRENT_GEOJSON_PATH,
                docs_geojson_path,
                exc,
            )

    # --- Rebuild archive GeoJSON + manifest ----------------------------
    if not dry_run:
        logging.info("Rebuilding archive GeoJSON files and manifest...")
        build_archives.main()
    else:
        logging.info("[dry-run] would rebuild archives and manifest")

    return stats


# ---- CLI entry point ------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """Entry point for the regeneration script."""
    ap = argparse.ArgumentParser(
        description=(
            "Re-parse all generated GeoJSON warning files using the "
            "current (upgraded) parser routines."
        )
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be regenerated without writing files",
    )
    ap.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Enable debug-level logging",
    )
    ap.add_argument("--live-map-only", action="store_true",
                    help="Build just the live map from current feature files, without reparsing or archiving")
    args = ap.parse_args(argv)

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    if args.live_map_only:
        rebuild_current_geojson(dry_run=args.dry_run)
        return 0

    stats = regenerate_all(dry_run=args.dry_run)

    logging.info(
        "Navwarns: %d processed, %d files written, %d skipped",
        stats["navwarns_processed"],
        stats["navwarns_written"],
        stats["navwarns_skipped"],
    )
    logging.info(
        "PRIPs:    %d processed, %d files written, %d skipped",
        stats["prips_processed"],
        stats["prips_written"],
        stats["prips_skipped"],
    )
    logging.info(
        "History:  %d processed, %d files written, %d skipped",
        stats.get("history_processed", 0),
        stats.get("history_written", 0),
        stats.get("history_skipped", 0),
    )

    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
