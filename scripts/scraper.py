"""Download, scrape and parse NavWarn (SMAPS category 14) messages from NGA MSI.

Process:
1. Hit API endpoint that yields XML listing active SMAPS records for NAVAREA C (Arctic) category 14.
2. Iterate each <smapsActiveEntity><msgText> block.
3. Parse its free-text portion (which itself can contain multiple NAVWARN messages) using parser.parse_navwarns.
4. Write each parsed message to current/ directory as JSON (one file per NAVWARN msg_id+dtg hash).

This keeps idempotency: existing files are skipped unless --force is used.
"""

from __future__ import annotations

import argparse
import datetime
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Iterable, Any, List, Optional
import requests
from xml.etree import ElementTree as ET

try:
    from . import parser as navparser  # type: ignore
    from . import cleanup  # type: ignore
    from .feature_json import feature_json
except ImportError:  # running as a script
    import importlib.util, pathlib
    from feature_json import feature_json

    this_dir = pathlib.Path(__file__).resolve().parent
    parser_path = this_dir / "parser.py"
    spec = importlib.util.spec_from_file_location("navparser", parser_path)
    navparser = importlib.util.module_from_spec(spec)  # type: ignore
    assert spec and spec.loader
    spec.loader.exec_module(navparser)  # type: ignore

    cleanup_path = this_dir / "cleanup.py"
    spec_clean = importlib.util.spec_from_file_location("cleanup", cleanup_path)
    cleanup = importlib.util.module_from_spec(spec_clean)  # type: ignore
    assert spec_clean and spec_clean.loader
    spec_clean.loader.exec_module(cleanup)  # type: ignore

API_URL = "https://msi.nga.mil/api/publications/smaps?navArea=C&status=active&category=14&output=xml"
CURRENT_DIR = Path("current")
OUTPUT_DIR = CURRENT_DIR / "navwarns"
MAX_RETRIES = 4
RETRY_BACKOFF = 2.0
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"
        " (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
    ),
    "Accept": "application/xml, text/xml, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://msi.nga.mil/",
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)


def ensure_output_dir() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def fetch_xml(url: str = API_URL) -> str:
    """Fetch XML from *url* with retries and backoff.

    Validates the response looks like XML before returning.
    Raises RuntimeError when all retries are exhausted.
    """
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            r = requests.get(
                url,
                timeout=60,
                headers=HEADERS,
            )
            r.raise_for_status()
        except requests.RequestException as exc:
            logging.warning(
                "Request error (attempt %d/%d): %s",
                attempt,
                MAX_RETRIES,
                exc,
            )
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_BACKOFF**attempt)
                continue
            raise

        text = r.text.strip()
        if text.startswith("<") and "<html" not in text[:200].lower():
            return text

        logging.warning(
            "Non-XML response (attempt %d/%d), " "Content-Type: %s",
            attempt,
            MAX_RETRIES,
            r.headers.get("content-type", "unknown"),
        )
        if attempt < MAX_RETRIES:
            time.sleep(RETRY_BACKOFF**attempt)

    raise RuntimeError(
        "API returned non-XML response after "
        f"{MAX_RETRIES} attempts (possible bot protection). "
        f"Content-Type: {r.headers.get('content-type', 'unknown')}"
    )


def extract_msg_text_blocks(xml_text: str) -> Iterable[str]:
    """Yield free-text NAVWARN bulletin blocks from the original SMAPS XML format."""
    root = ET.fromstring(xml_text)
    for ent in root.findall("smapsActiveEntity"):
        msg_el = ent.find("msgText")
        if msg_el is not None and (text := msg_el.text):
            yield text.strip()


def message_filename(msg: Any) -> str:
    base_id = msg.msg_id or "NOID"
    import re as _re

    safe = _re.sub(r"[^A-Za-z0-9_.-]+", "_", base_id)
    return f"{safe}.json"


def serialize_message(msg: Any) -> dict:
    if hasattr(msg, "to_geojson_feature"):
        return msg.to_geojson_feature()
    # Fallback (should not usually happen)
    coords = getattr(msg, "coordinates", []) or []
    geometry = {"type": "Point", "coordinates": []}
    if coords:
        lat, lon = coords[0]
        geometry = {"type": "Point", "coordinates": [lon, lat]}
    return {
        "type": "Feature",
        "id": getattr(msg, "msg_id", None),
        "geometry": geometry,
        "properties": {"raw": str(msg), "cancelled_by": None},
    }


def serialize_message_features(msg: Any) -> List[dict]:
    """Return one or more GeoJSON Feature dicts for *msg*.

    Multi-group messages (e.g. areas A, B, C) are expanded into
    separate features so each area can be stored and classified
    independently.
    """
    if hasattr(msg, "to_geojson_features"):
        return msg.to_geojson_features()
    return [serialize_message(msg)]


_MONTH_MAP = {
    "JAN": 1,
    "FEB": 2,
    "MAR": 3,
    "APR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AUG": 8,
    "SEP": 9,
    "OCT": 10,
    "NOV": 11,
    "DEC": 12,
}


def _parse_inforce_warnings(text_body: str) -> List[str]:
    """Extract warning references from broadcast messages listing in-force warnings."""
    if not text_body:
        return []

    lines = [line.strip() for line in text_body.splitlines()]
    collecting = False
    collected: List[str] = []

    for line in lines:
        upper = line.upper()
        if not collecting:
            if "INFORCE WARNINGS ARE LISTED HERE" in upper:
                collecting = True
            continue

        if re.match(r"^\d+\.", line):
            break
        if line:
            collected.append(line)

    if not collected:
        return []

    warnings: List[str] = []
    for match in re.findall(r"\b\d+/\d{2}\b", " ".join(collected)):
        if match not in warnings:
            warnings.append(match)
    return warnings


def _parse_cancel_date(raw: str) -> Optional[str]:
    """Parse a cancel-date string like '050214Z FEB 2011'.

    Returns ISO-8601 string or None on failure.
    """
    import re as _re

    m = _re.match(
        r"(\d{2})(\d{2})(\d{2})Z\s+([A-Z]{3})\s+(\d{4})",
        raw.strip(),
    )
    if m:
        day, hour, minute = (
            int(m.group(1)),
            int(m.group(2)),
            int(m.group(3)),
        )
        mon = _MONTH_MAP.get(m.group(4))
        yr = int(m.group(5))
        if mon:
            try:
                return datetime.datetime(
                    yr,
                    mon,
                    day,
                    hour,
                    minute,
                    tzinfo=datetime.timezone.utc,
                ).isoformat()
            except ValueError:
                pass
    return None


def xml_canceller(ent: ET.Element) -> Optional[str]:
    number = ent.findtext("cancelMsgNumber")
    year = ent.findtext("cancelMsgYear")
    area = ent.findtext("cancelNavArea")
    if not number or not year or not area or area != ent.findtext("navArea"):
        return None
    if number == ent.findtext("msgNumber") and year == ent.findtext("msgYear"):
        return "self"
    return f"HYDROARC {number}/{year[-2:]}"


def parse_broadcast_warn_xml(
    xml_text: str,
) -> List[Any]:  # returns list[NavwarnMessage]
    """Parse historical broadcast-warn XML into NavwarnMessage objects.

    Each child element (e.g. <broadcastWarnCancelledEntity>) is a single
    message with structured metadata fields and a <text> body.
    """
    root = ET.fromstring(xml_text)
    if root.tag != "broadcast-warn":
        return []
    messages: List[Any] = []
    for ent in list(root):
        if not ent.tag.endswith("Entity"):
            continue
        msg_year = (ent.findtext("msgYear") or "").strip()
        msg_number = (ent.findtext("msgNumber") or "").strip()
        subregion = (ent.findtext("subregion") or "").strip()
        text_body = (ent.findtext("text") or "").strip()
        issue_date = (ent.findtext("issueDate") or "").strip()
        cancel_date_raw = (ent.findtext("cancelDate") or "").strip()

        raw_dtg = ""
        if issue_date:
            parts = issue_date.split()
            if len(parts) >= 3 and parts[0].endswith("Z"):
                raw_dtg = f"{parts[0]} {parts[1]} {parts[2][-2:]}"
            else:
                raw_dtg = issue_date
        year2 = msg_year[-2:] if len(msg_year) >= 2 else msg_year
        if msg_number and year2:
            if subregion:
                msg_id = f"HYDROARC {msg_number}/{year2}({subregion})"
            else:
                msg_id = f"HYDROARC {msg_number}/{year2}"
        else:
            msg_id = None

        inforce_warnings = _parse_inforce_warnings(text_body)
        cancellations = navparser.parse_cancellations(text_body)
        coords = navparser.parse_coordinates(text_body)
        hazard = navparser.classify_hazard(text_body)
        geometry, radius = navparser.analyze_geometry(text_body, coords)
        groups = navparser.parse_coordinate_groups(text_body)

        # Parse structured <cancelDate> (e.g. "050214Z FEB 2011")
        cancel_date_iso = None
        if cancel_date_raw:
            cancel_date_iso = _parse_cancel_date(cancel_date_raw)

        messages.append(
            navparser.NavwarnMessage(
                dtg=navparser.parse_dtg(raw_dtg) if raw_dtg else None,
                raw_dtg=raw_dtg,
                msg_id=msg_id,
                coordinates=coords,
                inforce_warnings=inforce_warnings,
                cancellations=cancellations,
                hazard_type=hazard,
                geometry=geometry,
                radius=radius,
                groups=groups,
                body=text_body,
                cancel_date=cancel_date_iso,
                cancelled_by=xml_canceller(ent) if cancel_date_iso else None,
            )
        )
    return messages


def _feature_filename(feat_id: str) -> str:
    """Derive a safe filename from a GeoJSON Feature id."""
    import re as _re

    safe = _re.sub(r"[^A-Za-z0-9_.-]+", "_", feat_id)
    return f"{safe}.json"


def store_messages(
    messages: Iterable[Any], force: bool = False, output_dir: Path = OUTPUT_DIR
) -> set[str]:
    ensure_output_dir()
    output_dir.mkdir(parents=True, exist_ok=True)
    active_filenames = set()
    for m in messages:
        # If message doesn't have DTG, assign current timestamp as first-seen date
        if m.dtg is None:
            m.dtg = datetime.datetime.now(datetime.timezone.utc)
            # Also update raw_dtg if it's empty or just contains the message ID
            if not m.raw_dtg or m.raw_dtg.startswith(m.msg_id or ""):
                m.raw_dtg = m.dtg.strftime("%d%H%MZ %b %y").upper()

        feats = serialize_message_features(m)
        for feat in feats:
            feat_id = feat.get("id") or m.msg_id or "NOID"
            fname = _feature_filename(feat_id)
            active_filenames.add(fname)
            path = output_dir / fname

            # If file exists and not force, preserve existing data
            if path.exists() and not force:
                continue

            base_glob = fname.split(".json")[0] + "_*.json"
            for old in output_dir.glob(base_glob):
                try:
                    old.unlink()
                except OSError:
                    pass
            path.write_text(feature_json(feat), encoding="utf-8")
    return active_filenames


def run_scrape(
    url: str = API_URL,
    force: bool = False,
    dry_run: bool = False,
    store_xml: bool = False,
    output_dir: Path = OUTPUT_DIR,
) -> int:
    xml_text = fetch_xml(url)
    if store_xml:
        xml_name = url.split("/")[-1] + ".xml"
        (OUTPUT_DIR / xml_name).write_text(xml_text, encoding="utf-8")
    total_written = 0
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise RuntimeError(f"Failed to parse XML: {e}")
    if root.tag == "broadcast-warn":
        navmsgs = parse_broadcast_warn_xml(xml_text)
        if dry_run:
            for m in navmsgs:
                for feat in serialize_message_features(m):
                    print(json.dumps(feat, ensure_ascii=False))
        else:
            active = store_messages(navmsgs, force=force, output_dir=output_dir)
            total_written += len(active)
            cleanup.cleanup(active, output_dir, "HYDROARC_*.json")
        return total_written
    # SMAPS active format
    all_active = set()
    for block in extract_msg_text_blocks(xml_text):
        navmsgs = navparser.parse_navwarns(block)
        if dry_run:
            for m in navmsgs:
                for feat in serialize_message_features(m):
                    print(json.dumps(feat, ensure_ascii=False))
        else:
            active = store_messages(navmsgs, force=force, output_dir=output_dir)
            total_written += len(active)
            all_active.update(active)

    if not dry_run and all_active:
        cleanup.cleanup(all_active, output_dir, "HYDROARC_*.json")

    return total_written


# --- Generic parse function for tests (accepts path or XML string) ---
def parse(arg: str | os.PathLike[str]) -> list[Any]:  # pragma: no cover - thin wrapper
    """Parse a broadcast-warn or SMAPS XML document and return list of NavwarnMessage.

    Accepts either a filesystem path or an XML string. This provides a simple
    stable parsing entrypoint for tests expecting a generic 'parse' callable.
    """
    if isinstance(arg, (str, Path)) and Path(arg).exists():
        xml_text = Path(arg).read_text(encoding="utf-8")
    else:
        xml_text = str(arg)
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    if root.tag == "broadcast-warn":
        return parse_broadcast_warn_xml(xml_text)
    # SMAPS style: flatten all blocks' messages
    messages: list[Any] = []
    for block in extract_msg_text_blocks(xml_text):
        messages.extend(navparser.parse_navwarns(block))
    return messages


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Scrape active NAVWARN SMAPS (category 14) messages"
    )
    ap.add_argument(
        "--force", action="store_true", help="Overwrite existing message JSON files"
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Print parsed messages to stdout instead of writing files",
    )
    ap.add_argument("--xml-out", help="Write retrieved raw XML to this file path")
    args = ap.parse_args(argv)

    try:
        xml_text = fetch_xml()
        if args.xml_out:
            Path(args.xml_out).write_text(xml_text, encoding="utf-8")
        if args.dry_run:
            root = ET.fromstring(xml_text)
            if root.tag == "broadcast-warn":
                for m in parse_broadcast_warn_xml(xml_text):
                    for feat in serialize_message_features(m):
                        print(json.dumps(feat, ensure_ascii=False))
            else:
                for block in extract_msg_text_blocks(xml_text):
                    for m in navparser.parse_navwarns(block):
                        for feat in serialize_message_features(m):
                            print(json.dumps(feat, ensure_ascii=False))
            return 0
        written = 0
        root = ET.fromstring(xml_text)
        if root.tag == "broadcast-warn":
            messages = parse_broadcast_warn_xml(xml_text)
            confirmed = {m.msg_id for m in messages if m.msg_id and not m.cancel_date}
            active_files = store_messages(
                messages, force=args.force
            )
            written = len(active_files)
            cleanup.cleanup(active_files, OUTPUT_DIR, "HYDROARC_*.json")
        else:
            all_active = set()
            confirmed = set()
            for block in extract_msg_text_blocks(xml_text):
                messages = navparser.parse_navwarns(block)
                confirmed.update(m.msg_id for m in messages if m.msg_id)
                active_files = store_messages(
                    messages, force=args.force
                )
                written += len(active_files)
                all_active.update(active_files)
            cleanup.cleanup(all_active, OUTPUT_DIR, "HYDROARC_*.json")
        cleanup.record_in_force(CURRENT_DIR, "HYDROARC", confirmed,
                                datetime.datetime.now(datetime.timezone.utc))
        print(f"Wrote {written} new/updated message files")
        if written > 0:
            with open(
                CURRENT_DIR / ".scrape_timestamp_HYDROARC", "w", encoding="utf-8"
            ) as f:
                f.write(f"{datetime.datetime.now(datetime.timezone.utc).isoformat()}\n")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
