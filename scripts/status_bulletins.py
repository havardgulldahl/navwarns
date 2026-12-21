"""Extract administrative evidence; omit only messages with no other content."""

import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from .feature_json import dump_collection
    from .parser import activity_dates, refresh_topic_labels
else:
    from feature_json import dump_collection
    from parser import activity_dates, refresh_topic_labels

REFERENCE = r"\d+(?:/(?:\d{4}|\d{2}))?"
LIST = rf"{REFERENCE}(?:(?:,\s*(?:AND )?| AND ){REFERENCE})*"
CLOCK = (
    r"(?:\d{1,6}(?::\d{2})?Z?\b(?! SERIES)|UTC|ON|JAN(?:UARY)?|FEB(?:RUARY)?|"
    r"MAR(?:CH)?|APR(?:IL)?|MAY|JUN(?:E)?|JUL(?:Y)?|AUG(?:UST)?|SEP(?:TEMBER)?|"
    r"OCT(?:OBER)?|NOV(?:EMBER)?|DEC(?:EMBER)?)"
)
DATE = rf"{CLOCK}(?:[ ,]+{CLOCK})*"
NGA_FOOTER = (
    r"THE COMPLETE TEXT OF ALL IN-FORCE HYDROARC BROADCAST WARNINGS ARE AVAILABLE "
    r"ON THE NGA MARITIME SAFETY INFORMATION WEBSITE AT: MSI\.NGA\.MIL/NAVWARNINGS\.?"
    r"(?: ALTERNATIVELY, THESE MAY BE REQUESTED BY E-MAIL FROM NGA AT NAVSAFETY@NGA\.MIL\.?)?"
)
UKHO_NOTES = (
    r"NOTES: A\. TEXTS OF NAVAREA I WARNINGS ISSUED EACH WEEK ARE PUBLISHED IN WEEKLY "
    r"EDITIONS OF THE ADMIRALTY NOTICES TO MARINERS BULLETIN \(ANMB\)\. "
    r"B\. NAVAREA I WARNINGS LESS THAN 42 DAYS OLD \(\d+/\d+ ONWARD\) ARE PROMULGATED "
    r"VIA ENHANCED GROUP CALL \(EGC\) AND/OR RELEVANT NAVTEX TRANSMITTERS\. "
    r"C\. THE COMPLETE TEXTS OF ALL IN-FORCE NAVAREA I WARNINGS, INCLUDING THOSE WHICH "
    r"ARE NO LONGER BEING BROADCAST, ARE REPRINTED IN SECTION III OF ANMB IN WEEKS "
    r"1, 13, 26 AND 39 AND ARE ALSO AVAILABLE FROM THE UKHO WEBSITE AT: "
    r"HTTPS://MSI\.ADMIRALTY\.CO\.UK/RADIONAVIGATIONALWARNINGS\. "
    r"ALTERNATIVELY, THESE MAY BE REQUESTED BY E-MAIL FROM NAVAREA I CO-ORDINATOR AT: "
    r"NAVWARNINGS@UKHO\.GOV\.UK"
)


def parse_status_bulletin(feature: dict) -> dict[str, set[str]] | None:
    props = feature.get("properties") or {}
    body = props.get("body") or ""
    if not re.search(r"in[ -]?force|cancel", body, re.I):
        return None
    header = re.fullmatch(r"([A-Z][A-Z 0-9-]*?) (\d+)/(\d{2}|\d{4})",
                          str(props.get("msg_id") or feature.get("id")).upper())
    if not header:
        return None
    family, number, year = header.groups()
    text = re.sub(r"&NBSP;?", " ", body.upper().strip())
    text = re.sub(r"^\d{6}Z [A-Z]{3}(?: \d{2})?\s*\n", "", text)
    text = re.sub(rf"^(?:\[[^\]\n]+\]\s*)?{family} \(?{number}/{year}\)?\.?\s*", "", text)
    text = " ".join(re.sub(r"^\s*\d+\.\s*", "", text, flags=re.M).split())
    active, cancelled = set(), set()

    def collect(refs, target, default_year=year):
        for n, y in re.findall(r"(\d+)(?:/(\d+))?", refs):
            target.add(f"{family} {int(n)}/{(y or default_year)[-2:]}")
        return ""

    for pattern in (rf"\bCANCEL (?:{family} )?({LIST})(?=[. ]|$)",
                    rf"\b{family} (?:WARNINGS? )?({LIST}) (?:IS |ARE )?CANCELL?ED\b"):
        text = re.sub(pattern, lambda m: collect(m[1], cancelled), text)
    text = re.sub(r"\bCANCEL THIS (?:WARNINGS?|MSG|MESSAGE)\b", "", text)

    heading = (
        rf"^(?:(?:AS OF|AT) {DATE}(?: AT {DATE})?,? )?"
        rf"(?:(?:THE FOLLOWING|THESE ARE THE|LIST OF CURRENT) )?{family} WARNINGS "
        rf"(?:ARE )?(?:CURRENTLY )?IN[ -]?FORCE\b(?: (?:AS OF|AT) {DATE})?[.:]?\s*"
        rf"|^LIST OF IN-FORCE {family} WARNINGS AS OF {DATE}:\s*"
    )
    text, matched = re.subn(heading, "", text)
    if matched:
        if family == "NAVAREA I":
            text = re.sub(UKHO_NOTES, "", text)
        text = text.removeprefix("ALL THE INFORCE WARNINGS ARE LISTED HERE.")
        text = re.sub(NGA_FOOTER, "", text).replace("SEE LATEST BULLETINS FOR DETAILS.", "")
        text = re.sub(rf"(\d{{4}}) SERIES:\s*({LIST})", lambda m: collect(m[2], active, m[1]), text)
        text = re.sub(rf"({LIST})(?: FROM THE (\d{{4}}) SERIES)?",
                      lambda m: collect(m[1], active, m[2] or year), text)
    if (active or cancelled) and not text.strip(". "):
        return {"active": active, "cancelled": cancelled}
    return None


def audit_bulletins(features: list, year: int, archives: Path) -> None:
    """Compare explicit references with inferred validity, including earlier years."""
    bulletins = {}
    for feature in features:
        p = feature.get("properties") or {}
        date = (p.get("dtg") or p.get("valid_from") or "")[:10]
        if date.startswith(f"{year}-") and (refs := parse_status_bulletin(feature)):
            bulletins[p.get("msg_id") or feature["id"]] = date, refs
    if not bulletins:
        return
    wanted = {ref for _, refs in bulletins.values() for group in refs.values() for ref in group}
    records = defaultdict(list)

    def index(collection):
        for f in collection:
            p = f.get("properties") or {}
            mid = re.sub(r"#grp\d+$", "", str(p.get("msg_id") or f.get("id")), flags=re.I)
            mid = re.sub(r" 0*(\d+)/(?:20)?(\d{2})$", r" \1/\2", mid.upper())
            if mid in wanted:
                records[mid].append(p)

    index(features)
    for yy in sorted({int(ref[-2:]) + 2000 for ref in wanted} - {year}):
        archive = archives / f"archive{yy}.geojson"
        if archive.exists():
            with archive.open(encoding="utf-8") as stream:
                index(json.load(stream)["features"])

    counts = {"consistent": 0, "conflicts": 0, "unknown": 0}
    for mid, (date, refs) in bulletins.items():
        for status, group in refs.items():
            for ref in sorted(group - {mid}):
                matches = records[ref]
                if not matches or any(not (p.get("valid_from") or p.get("dtg")) for p in matches):
                    counts["unknown"] += 1
                    print(f"{mid}: {ref} {status} on {date}; missing record or start date")
                    continue
                if status == "active":
                    consistent = any((p.get("valid_from") or p["dtg"])[:10] <= date and
                                     (not p.get("valid_until") or p["valid_until"][:10] >= date)
                                     for p in matches)
                else:
                    consistent = all(p.get("valid_until") and p["valid_until"][:10] <= date for p in matches)
                counts["consistent" if consistent else "conflicts"] += 1
                if not consistent:
                    print(f"{mid}: {ref} reported {status} on {date}, inconsistent with archive validity")
    print(f"  {year}: checked {len(bulletins)} status bulletins: {counts}")


def published_features(features: list) -> list:
    published = [f for f in features if parse_status_bulletin(f) is None]
    for feature in published:
        props = feature.get("properties") or {}
        refresh_topic_labels(props)
        if not str(props.get("msg_id")).startswith("ANDOYA_"):
            stamp = props.get("dtg")
            try:
                dtg = datetime.fromisoformat(stamp) if isinstance(stamp, str) else None
            except ValueError:
                dtg = None
            props.pop("active_from", None)
            props.pop("active_until", None)
            props.update(activity_dates(props.get("body") or "", props.get("year"), dtg))
    return published


def recent_bulletin_refs(feature: dict, cutoff: datetime, now: datetime) -> dict[str, str]:
    """A dated in-force list is positive evidence even if it is not published."""
    props = feature.get("properties") or {}
    stamp = props.get("dtg") or props.get("valid_from")
    if not isinstance(stamp, str):
        return {}
    try:
        issued = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return {}
    if issued.tzinfo is None:
        issued = issued.replace(tzinfo=timezone.utc)
    if cutoff < issued <= now and (refs := parse_status_bulletin(feature)):
        return dict.fromkeys(refs["active"], issued.astimezone(timezone.utc).date().isoformat())
    return {}


if __name__ == "__main__":
    collection = json.load(sys.stdin)
    collection["features"] = published_features(collection["features"])
    dump_collection(collection, sys.stdout)
    print()
