#!/usr/bin/env python3
import os
import re
import sys
import time
import math
import logging
from typing import Any, List, Tuple
from urllib.parse import urljoin, urlparse
from pydantic import BaseModel
import requests
from bs4 import BeautifulSoup
import datetime

"""
Downloader for Russian PRIPs  - Coastal Warnings

Configure BASE_URL and START_PATH below as needed.
"""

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

from pathlib import Path

# ---------------- Configuration ----------------
PRIP_MURMANSK = "https://www.mapm.ru/Prip"
PRIP_ARKHANGELSK = "https://www.mapm.ru/PripAr"
PRIP_WEST = "https://www.mapm.ru/PripW"
PRIP_URLS = (PRIP_MURMANSK, PRIP_ARKHANGELSK, PRIP_WEST)
MAPM_CA = Path(__file__).with_name("mapm-root-ca.pem")

OUT_DIR = f"history/{datetime.datetime.now().strftime('%Y')}/PRIP"  # output directory for downloaded pages
CURRENT_DIR = Path("current")
REQUEST_TIMEOUT = 20  # seconds
MAX_RETRIES = 4
RETRY_BACKOFF = 2.0  # exponential backoff factor
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_9_3) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/35.0.1916.47 Safari/537.36"
}
# ------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)


class Prip(BaseModel):
    header: str
    text: str


session = requests.Session()
session.headers.update(HEADERS)


def fetch(url: str) -> requests.Response:
    """Fetch URL with retries."""
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            if url in PRIP_URLS:
                resp = session.get(
                    url, timeout=REQUEST_TIMEOUT, verify=str(MAPM_CA), allow_redirects=False
                )
            else:
                resp = session.get(url, timeout=REQUEST_TIMEOUT)
            if 200 <= resp.status_code < 300:
                return resp
            else:
                logging.warning("HTTP %s for %s", resp.status_code, url)
        except requests.RequestException as e:
            logging.warning(
                "Request error on %s (attempt %d/%d): %s", url, attempt, MAX_RETRIES, e
            )
        if attempt < MAX_RETRIES:
            sleep_s = (RETRY_BACKOFF ** (attempt - 1)) + (0.1 * attempt)
            time.sleep(sleep_s)
    raise RuntimeError(f"Failed to fetch {url} after {MAX_RETRIES} attempts")


def save_content(content: bytes, filename: str):
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, filename)
    with open(path, "wb") as f:
        f.write(content)
    logging.info("Saved %s", path)


def filename_from_url(url: str) -> str:
    stub = os.path.basename(urlparse(url).path)
    return stub + datetime.datetime.now().strftime("_%Y-%m-%d") + ".html"


def extract_prips_from_html(html: bytes) -> List[Prip]:
    """
    Extract individual navwarns from the HTML content.
    """
    soup = BeautifulSoup(html, "html.parser")
    prips = []
    # Example: assuming navwarns are in <div class="col-md-12">...</div>
    for div in soup.find_all("div", class_="col-md-12"):
        try:
            header = div.find("span").get_text(strip=True)
            text = div.find("pre").get_text(strip=True)
            prips.append(Prip(header=header, text=text))
        except Exception as e:
            logging.debug(f"Error getting Prip from {repr(div)}: {str(e)}")
    return prips


def record_roster(html: bytes) -> None:
    """Only the dated roster confirms a PRIP; older texts remain on these pages."""
    soup = BeautifulSoup(html, "html.parser")
    regions = {"МУРМАНСК": "MURMANSK", "АРХАНГЕЛЬСК": "ARKHANGELSK", "ЗАПАД": "WEST"}
    for header in soup.find_all("b"):
        m = re.fullmatch(r"ДЕЙСТВУЮЩИЕ ПРИП (\w+) НА (\d{6}) (\w+) (\d{4}) ГОДА",
                         " ".join(header.get_text().upper().split()))
        if not m or m[1] not in regions:
            continue
        month = navparser._ru_month_to_en(m[3][:3])
        block = header.find_next_sibling("pre")
        if not month or not block:
            break
        observed = datetime.datetime.strptime(f"{m[2]} {month} {m[4]}", "%d%H%M %b %Y")
        region = regions[m[1]]
        roster = block.get_text().partition("=")[0]
        ids = set()
        series_year = None
        for line in roster.splitlines():
            line = line.strip()
            if not line:
                continue
            series = re.fullmatch(r"(\d{4})\s+ГОД\s+([\d,\s]+)", line)
            if series:
                series_year, line = series.groups()
            if series_year and re.fullmatch(r"[\d,\s]+", line):
                ids.update(f"PRIP {region} {int(n)}/{series_year[-2:]}"
                           for n in re.findall(r"\d+", line))
            elif series_year:
                break
        if ids:
            cleanup.record_in_force(CURRENT_DIR, f"PRIP_{region}", ids,
                                    observed.replace(tzinfo=datetime.timezone.utc))
            return
        break
    logging.warning("No dated in-force roster recognized on PRIP page")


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
        "id": getattr(msg, "msg_id") + "/" + getattr(msg, "year", ""),
        "geometry": geometry,
        "properties": {"raw": str(msg), "cancelled_by": None},
    }


def serialize_message_features(msg: Any) -> List[dict]:
    """Return one or more GeoJSON Feature dicts for *msg*."""
    if hasattr(msg, "to_geojson_features"):
        return msg.to_geojson_features()
    return [serialize_message(msg)]


def main(parse_files: List = []):
    raw_prips: List[Prip] = []
    # Download each page
    if len(parse_files) > 0:
        # use local files
        for _file in parse_files:
            with open(_file, "rb") as f:
                raw_prips.extend(extract_prips_from_html(f.read()))
    else:
        for url in PRIP_URLS:
            try:
                resp = fetch(url)
                save_content(resp.content, filename_from_url(url))
                raw_prips.extend(extract_prips_from_html(resp.content))
                record_roster(resp.content)
            except Exception as e:
                logging.error("Failed to download %s: %s", url, e)

        logging.info("Done. Files saved in: %s", os.path.abspath(OUT_DIR))

    logging.info("Got %d raw prips", len(raw_prips))

    # Save prips to a file
    if raw_prips:
        prips_location = CURRENT_DIR / "prips"
        prips_location.mkdir(parents=True, exist_ok=True)
        parsed_prips = navparser.parse_prips([(p.header, p.text) for p in raw_prips])
        active_filenames = set()
        for m in parsed_prips:
            # If message doesn't have DTG, assign current timestamp as first-seen date
            if m.dtg is None:
                m.dtg = datetime.datetime.now(datetime.timezone.utc)
                # Also update raw_dtg if it's empty or just contains the message ID
                if not m.raw_dtg or m.raw_dtg.startswith(m.msg_id or ""):
                    m.raw_dtg = m.dtg.strftime("%d%H%MZ %b %y").upper()

            for feat in serialize_message_features(m):
                feat_id = feat.get("id") or getattr(m, "msg_id", None) or "unknown_id"
                safe_id = re.sub(r"[^\w\-]", "_", str(feat_id))
                filename = f"{safe_id}.json"
                active_filenames.add(filename)
                filepath = prips_location / filename

                # If file already exists, skip to preserve original DTG.
                if filepath.exists():
                    logging.debug("Skipping existing file: %s", filename)
                    continue

                filepath.write_text(feature_json(feat), encoding="utf-8")

        cleanup.cleanup(active_filenames, prips_location, "PRIP_*.json")

        with open(CURRENT_DIR / ".scrape_timestamp_PRIP", "w", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now(datetime.timezone.utc).isoformat()}\n")

        logging.info(
            "Extracted %d prips from %d raw prips to %s",
            len(parsed_prips),
            len(raw_prips),
            CURRENT_DIR,
        )

    else:
        logging.info("No PRIPs extracted.")


if __name__ == "__main__":
    # Allow optional overrides from command line:
    import sys

    main(parse_files=sys.argv[1:])
