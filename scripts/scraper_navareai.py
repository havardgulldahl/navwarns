"""Scrape UKHO's in-force NAVAREA I warnings (not UK Coastal/WZ warnings)."""

import logging
import re
from datetime import datetime, timezone
from pathlib import Path

from bs4 import BeautifulSoup, Tag

if __package__:
    from .cleanup import cleanup, record_in_force
    from .parser import parse_navwarns
    from .scraper_navareaxix_api import write_features
    from .scraper_navtex_sweden import fetch
else:
    from cleanup import cleanup, record_in_force
    from parser import parse_navwarns
    from scraper_navareaxix_api import write_features
    from scraper_navtex_sweden import fetch

PAGE_URL = (
    "https://msi.admiralty.co.uk/RadioNavigationalWarnings"
    "?TermStoreId=edba3e57-06d1-43a1-b1aa-cd37f230a5f3"
    "&TermSetId=41e4d507-3ce2-45c5-9546-770d62bf0bc6"
    "&TermId=4b956c8e-d5f7-4131-9026-2d1bb33d717b#navarea1"
)


def warning_table(html: bytes) -> Tag:
    soup = BeautifulSoup(html, "html.parser")
    table = soup.select_one("table.rnw-allwarnings-table")
    if not table or not table.select_one("td[id^=Reference_]"):
        raise ValueError("Missing Admiralty warning table or references")
    return table


def extract_warnings(table: Tag) -> dict[str, tuple[str, str]]:
    warnings = {}
    for cell in table.select("td[id^=Reference_]"):
        ref = cell.get_text(strip=True)
        if re.fullmatch(r"WZ \d+/\d{2}", ref):
            continue
        if not re.fullmatch(r"NAVAREA I \d+/\d{2}", ref):
            raise ValueError(f"Unexpected Admiralty warning reference: {ref!r}")
        suffix = str(cell["id"]).removeprefix("Reference_")
        detail = table.find(id=f"collapse_{suffix}")
        header = detail.select_one(".warning-reference") if detail else None
        dtg = detail.select_one(".warning-date-time") if detail else None
        body = detail.select_one("pre.warning-description") if detail else None
        if not header or header.get_text(strip=True) != ref or not dtg or not body:
            raise ValueError(f"Incomplete Admiralty detail for {ref}")
        stamp = datetime.strptime(dtg.get_text(strip=True), "%d%H%M UTC %b %y")
        warning = stamp.strftime("%d%H%MZ %b %y").upper(), body.get_text().strip()
        if not warning[1] or warnings.setdefault(ref, warning) != warning:
            raise ValueError(f"Empty or conflicting Admiralty warning: {ref}")
    detail_refs = {
        tag.get_text(strip=True) for tag in table.select(".warning-reference")
        if tag.get_text(strip=True).startswith("NAVAREA I ")
    }
    if detail_refs != warnings.keys():
        raise ValueError("Admiralty warning summaries and details disagree")
    return warnings


def run(html: bytes, current: Path, history: Path) -> None:
    table = warning_table(html)
    warnings = extract_warnings(table)
    features = []
    for ref, (dtg, body) in warnings.items():
        messages = parse_navwarns(f"{dtg}\n{ref}\n{body}")
        if len(messages) != 1 or messages[0].msg_id != ref or not messages[0].dtg:
            raise ValueError(f"Could not parse {ref}")
        features.extend(messages[0].to_geojson_features())

    now = datetime.now(timezone.utc)
    snapshots = history / str(now.year) / "NAVAREAI"
    snapshots.mkdir(parents=True, exist_ok=True)
    # Keep the source evidence, not the surrounding form's anti-forgery token.
    (snapshots / f"NAVAREAI_{now.date()}.html").write_bytes(table.encode())
    out = current / "navwarns"
    active = write_features(features, out)
    cleanup(active, out, "NAVAREA_I_*.json", history)
    record_in_force(current, "NAVAREAI", warnings, now)
    (current / ".scrape_timestamp_NAVAREAI").write_text(now.isoformat() + "\n")
    logging.info("Processed %d NAVAREA I warnings", len(warnings))


if __name__ == "__main__":
    run(fetch(PAGE_URL).content, Path("current"), Path("history"))
