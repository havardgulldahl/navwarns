import re
import sys
import argparse
import json
from dataclasses import dataclass, field
import math
from datetime import date, datetime, timedelta, timezone
from dateutil import parser as dtparser  # still used as fallback
from typing import Any, List, Tuple, Optional, Dict
from shapely.geometry import LineString, MultiPoint, Point, Polygon, mapping
from shapely.ops import unary_union
from shapely.validation import explain_validity

try:
    from shapely import make_valid as _make_valid
except Exception:  # pragma: no cover - fallback for older Shapely
    try:
        from shapely.validation import make_valid as _make_valid  # type: ignore
    except Exception:  # pragma: no cover
        _make_valid = None

# --- Regex patterns ---
DTG_PATTERN = re.compile(r"(\d{6}Z [A-Z]{3} \d{2})")  # generic pattern
DTG_LINE_PATTERN = re.compile(r"^\d{6}Z [A-Z]{3} \d{2}\s*$", re.MULTILINE)
# Message identifier pattern. Supports:
#  - HYDROARC 123/24 (optionally with parentheses suffix)
#  - NAVAREA A 123/24 (existing)
#  - NAVAREA XX 112/25 (two-letter designators like 'XX' newly added)
#  - BALTIC SEA NAV WARN 001/26, DANISH NAV WARN 154/26, etc. (NAVTEX)
MSG_ID_PATTERN = re.compile(
    r"(HYDROARC \d+/\d+(?:\([^)]+\))?"
    r"|NAVAREA [A-Z0-9]{1,10} \d+/\d+"
    r"|[A-Z][A-Z -]+ NAV WARN \d+/\d+"
    r"|НАВАРЕА \d+ \d+/\d+)"
)
# Coordinate pair pattern supporting both DM (DD-MM.mm) and DMS (DD-MM-SS.ss) forms.
# DM minutes may also lack zero padding (e.g. 60-5.40N in Swedish NAVTEX). That form
# is only accepted at the start of a token, so it cannot match inside a malformed
# one such as 71-11-3N or 47.35-5N.
_TOKEN_START = r"(?<![\d-])(?<!\d[\.,])"
_LAT_PART = (
    r"(?:\d{2,3}-(?:\d{2}(?:[\.,]\d+)?|\d{2}-\d{2}(?:[\.,]\d+)?)"
    rf"|{_TOKEN_START}\d{{2}}-\d(?:[\.,]\d+)?)"
)
_LON_PART = (
    r"(?:\d{3}-(?:\d{2}(?:[\.,]\d+)?|\d{2}-\d{2}(?:[\.,]\d+)?)"
    rf"|{_TOKEN_START}\d{{3}}-\d(?:[\.,]\d+)?)"
)
COORD_PATTERN = re.compile(rf"({_LAT_PART}[NS])\s+({_LON_PART}[EW])", re.I)
_PREFIX_COORD_PAIR = re.compile(
    rf"\b([NS])({_LAT_PART})[^\S\n]+([EW])({_LON_PART})(?!\w|[.,-]\d)", re.I
)
_PREFIX_DM = re.compile(
    r"\b([NS])(\d{2})[-°](\d{2}(?:[.,]\d+)?)[ \t]*"
    r"([EW])(\d{2,3})[-°](\d{2}(?:[.,]\d+)?)"
    r"(?:(?=[A-Z]\.[ \t]*[NS]\d)|(?!(?:\w|[.,-]\d)))", re.I
)
_SPACED_SUFFIX_DM = re.compile(
    r"(?<![\w.,-])(\d{2})[ \t]+(\d{2}(?:[.,]\d+)?[NS])[ \t]+"
    r"(\d{3})[ \t]+(\d{2}(?:[.,]\d+)?[EW])\b", re.I
)
_SPACED_SUFFIX_HEMISPHERES = re.compile(
    rf"(?<![\w.,-])({_LAT_PART})[ \t]*([NS])[ \t]+"
    rf"({_LON_PART})[ \t]*([EW])(?!\w|[.,-]\d)", re.I
)
_FLEX_SUFFIX_PAIR = re.compile(
    r"(?<![\w,-])(?<!\d\.)(\d{2,3})(?:[ \t]*[-–°º][ \t]*|[ \t]+)"
    r"(\d{1,2}(?:[.,]\d+)?)[ \t]*['′’]?[ \t]*([NS])"
    r"(?:[ \t,;/]+|[ \t]*-[ \t]*)"
    r"(\d{1,3})(?:[ \t]*[-–°º][ \t]*|[ \t]+)"
    r"(\d{1,2}(?:[.,]\d+)?)[ \t]*['′’]?[ \t]*([EW])"
    r"(?:(?=[A-Z]\.[ \t]*\d)|(?!(?:\w|[.,-]\d)))",
    re.I,
)
_COMPACT_SUFFIX_PAIR = re.compile(
    r"(?<![\w.,-])(\d{2})([0-5]\d(?:[.,]\d+)?)[ \t]*([NS])"
    r"[ \t]*-[ \t]*(\d{3})([0-5]\d(?:[.,]\d+)?)[ \t]*([EW])(?!\w|[.,-]\d)",
    re.I,
)
_SEPARATED_SUFFIX_LON = re.compile(
    rf"({_LAT_PART}[NS])(?:[ \t]*[.,-][ \t]*|[ \t]+)"
    r"(\d{1,3})(?:[ \t]*[-–°º][ \t]*|[ \t]+)"
    r"(\d{1,2}(?:[.,]\d+)?)[ \t]*([EW])(?!\w|[.,-]\d)",
    re.I,
)
_COMPACT_SUFFIX_LON = re.compile(
    rf"({_LAT_PART}[NS])[ \t]*[- ]+[ \t]*(\d{{3}})([0-5]\d(?:[.,]\d+)?)([EW])\b",
    re.I,
)
_SPACED_PREFIX_PAIR = re.compile(
    r"\b([NS])(\d{2})[^\S\r\n]+(\d{2}(?:[.,]\d+)?)[^\S\r\n]+"
    r"([EW])(\d{3})[^\S\r\n]+(\d{2}(?:[.,]\d+)?)(?!\w|[.,-]\d)", re.I
)
_SPACED_LON_PAIR = re.compile(
    rf"(?<![\w.,-])({_LAT_PART}[NS][ \t]+)(\d{{3}})[ \t]+(\d{{2}}(?:[.,]\d+)?[EW])\b", re.I
)
COORD_TOKEN_PATTERN = re.compile(r"\d[\d,\.-]*[NSEW]", re.I)
LAT_TOKEN_PATTERN = re.compile(rf"^{_LAT_PART}[NS]$")
LON_TOKEN_PATTERN = re.compile(rf"^{_LON_PART}[EW]$")
# Expanded cancellation recognition:
#  - HYDROARC X/Y
#  - plain X/Y (e.g. 47/18)
#  - THIS MSG <DTG>
#  - THIS MESSAGE <DD MON YY>
#  - THIS MSG <DD MON YY>
#  - THIS MSG <DDHHMMZ MON> (no year)
#  - THIS <DD MON YY> (no MSG/MESSAGE)
# Active-period pattern: "FROM DDMON[YY] TO DDMON[YY]"
# Year may appear on either or both sides; when absent it is inferred later.
FROM_TO_PERIOD_PATTERN = re.compile(
    r"\bFROM\s+(\d{1,2})\s*([A-Z]{3})\s*(\d{2})?\s+TO\s+(\d{1,2})\s*([A-Z]{3})\s*(\d{2})?\b"
)
# DTG range: "DDHHMM[Z|UTC] MON [YY] TO/THRU DDHHMM[Z|UTC] MON [YY]"
# Handles messages that give start and end as full timestamps without "FROM".
DTG_RANGE_PATTERN = re.compile(
    r"(\d{2})(\d{2})(\d{2})(?:Z| ?UTC)\s+([A-Z]{3})(?:\s+(\d{2}))?"
    r"\s+(?:TO|THRU)\s+"
    r"(\d{2})(\d{2})(\d{2})(?:Z| ?UTC)\s+([A-Z]{3})(?:\s+(\d{2}))?\b"
)

_MONTHS = {name: i for i, name in enumerate(
    "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), 1
)}
_MONTH = "(?:" + "|".join(_MONTHS) + ")"
_CLOCK = r"(?:[01]\d|2[0-3])[0-5]\d"
_ACTIVITY_DTG = re.compile(
    rf"\b(\d{{2}})({_CLOCK})(?:Z| ?UTC)(?: ({_MONTH})(?: (\d{{2}}))?)?"
    rf" (?:TO|THRU) (\d{{2}})({_CLOCK})(?:Z| ?UTC) ({_MONTH})(?: (\d{{2}})(?![-./]\d))?\b"
)
_ACTIVITY_DAYS = re.compile(
    rf"\b(?:DAILY(?: FROM)?|FROM) (\d{{1,2}})(?: *({_MONTH})(?: *(\d{{2}}))?)?"
    rf" (?:TO|THRU) (\d{{1,2}}) *({_MONTH})(?: *(?:20)?(\d{{2}})(?![-./]\d))?\b"
)
_ACTIVITY_DAY = re.compile(
    rf"\b(?:(\d{{1,2}}) (?:TO|THRU) )?(\d{{1,2}}) ({_MONTH}) "
    rf"({_CLOCK}) *(?:-|–|TO) *({_CLOCK}) UTC\b"
)
_ACTIVITY_EUROPE = re.compile(
    rf"\b(\d{{1,2}})\.? ({_MONTH}) ({_CLOCK})(?: UTC)? (?:TO|TIL) "
    rf"(\d{{1,2}})\.? ({_MONTH}) ({_CLOCK})(?: UTC)?(?: 20(\d{{2}}))?\b"
)
_ACTIVITY_COMPACT = re.compile(
    rf"\b(\d{{2}})({_CLOCK}) *[-–] *(\d{{2}})({_CLOCK}) UTC ({_MONTH})\b"
)
_ACTIVITY_DAILY = re.compile(rf"\bDAILY (\d{{1,2}}) *(-|–|AND) *(\d{{1,2}}) ({_MONTH})\b")
_ISO_DAY = r"20\d{2}-\d{2}-\d{2}"
_ACTIVITY_ISO = re.compile(
    rf"\b({_ISO_DAY})(?:(?: \d{{2}}:\d{{2}})? TO ({_ISO_DAY})|((?:\+\d{{2}})+)"
    rf"|(?= FROM \d{{2}}:\d{{2}}))\b(?!\+)"
)
_OTHER_DATE = re.compile(rf"\b(?:{_ISO_DAY}|\d{{6}}(?:Z| ?UTC)|\d{{1,2}}\.? *{_MONTH})\b")


def _iso_activity(match: re.Match) -> dict:
    first, last, extra_days = match.groups()
    try:
        start = date.fromisoformat(first)
        end = date.fromisoformat(last) if last else start
        for day in (extra_days or "").split("+")[1:]:
            following = start.replace(day=int(day))
            if following - end != timedelta(days=1):
                return {}
            end = following
    except ValueError:
        return {}
    if end < start:
        return {}
    return {"active_from": first, "active_until": end.isoformat()}


def activity_dates(body: str, year: Optional[int], dtg: Optional[datetime]) -> dict:
    """Only publish a single unambiguous interval, inclusive by UTC day."""
    text = " ".join((body or "").upper().split())
    text = re.sub(r"\bSEPT(?:EMBER)?\b", "SEP", text)
    text = re.split(r"\b(?:CANCEL (?:THIS )?(?:MSG|MESSAGE)|ОТМ ЭТОТ (?:НР|НОМЕР))\b",
                    text, maxsplit=1)[0]
    patterns = (_ACTIVITY_RU, _ACTIVITY_ISO, _ACTIVITY_EUROPE, _ACTIVITY_COMPACT,
                _ACTIVITY_DAILY, _ACTIVITY_DTG, _ACTIVITY_DAYS, _ACTIVITY_DAY)
    for pattern in patterns:
        match = pattern.search(text)
        if match:
            break
    else:
        return {}

    # Do not turn disjoint periods, exceptions or lists of days into one span.
    before, after = text[:match.start()], text[match.end():]
    remaining = before + " " + after
    if (
        _OTHER_DATE.search(remaining) or _OTHER_RU_DATE.search(remaining)
        or re.search(r"\b(?:КРОМЕ|ПО БУДНЯМ|ИСКЛЮЧАЯ \d+|RESERVE DAY|BACKUP DAY|ALTERNATE DAYS)\b", text)
        or re.search(r"\b(?:EXCEPT\w*|EXCLUDING|WEEKDAYS|MONDAYS|TUESDAYS|WEDNESDAYS|"
                     r"THURSDAYS|FRIDAYS|SATURDAYS|SUNDAYS)\b", text)
        or re.search(r"\b\d{1,2} *(?:AND|TO|THRU|И|ПО|,|/|-|–) *$", before)
        or re.match(r" (?:20\d{2}\b(?! ДО \d{4})|(?:AND|TO|THRU) \d)", after)
    ):
        return {}
    if pattern is _ACTIVITY_ISO:
        return _iso_activity(match)

    start_time = end_time = None
    if pattern is _ACTIVITY_RU:
        d1, start_time, m1, d2, end_time, m2, y2 = match.groups()
        if bool(start_time) != bool(end_time):
            return {}
        m1, m2, y1 = _RU_MONTH_MAP[m1 or m2], _RU_MONTH_MAP[m2], None
        # PRIP timestamps are often scrape dates, not the year of the notice.
        if year and dtg and dtg.year != year:
            dtg = None
    elif pattern is _ACTIVITY_EUROPE:
        d1, m1, start_time, d2, m2, end_time, y2 = match.groups()
        y1 = None
    elif pattern is _ACTIVITY_COMPACT:
        d1, start_time, d2, end_time, m2 = match.groups()
        m1, y1, y2 = m2, None, None
    elif pattern is _ACTIVITY_DAILY:
        d1, separator, d2, m2 = match.groups()
        if separator == "AND" and int(d2) != int(d1) + 1:
            return {}
        m1, y1, y2 = m2, None, None
    elif pattern is _ACTIVITY_DTG:
        d1, start_time, m1, y1, d2, end_time, m2, y2 = match.groups()
        m1 = m1 or m2
    elif pattern is _ACTIVITY_DAYS:
        d1, m1, y1, d2, m2, y2 = match.groups()
        m1 = m1 or m2
    else:
        first_day, d2, m2, start_time, end_time = match.groups()
        d1, m1, y1, y2 = first_day or d2, m2, None, None
    rollover = int(_MONTHS[m2] < _MONTHS[m1])
    if y1:
        first_year = 2000 + int(y1)
    elif y2:
        first_year = 2000 + int(y2) - rollover
    elif dtg:
        first_year = dtg.year
        if dtg.month == 12 and m1 == "JAN":
            first_year += 1
        elif dtg.month == 1 and m1 == "DEC":
            first_year -= 1
    elif isinstance(year, int) and 1000 <= year <= 9999:
        first_year = year
    else:
        return {}
    last_year = 2000 + int(y2) if y2 else first_year + rollover
    if last_year != first_year + rollover:
        return {}
    try:
        start = date(first_year, _MONTHS[m1], int(d1))
        end = date(last_year, _MONTHS[m2], int(d2))
    except ValueError:
        return {}
    if end < start or (start == end and start_time and end_time <= start_time):
        return {}
    return {"active_from": start.isoformat(), "active_until": end.isoformat()}


CANCEL_PATTERN = re.compile(
    r"CANCEL ("  # capture the target only
    r"HYDROARC \d+/\d+"  # structured HYDROARC
    r"|NAVAREA [A-Z0-9]{1,10} \d+/\d+"  # structured NAVAREA (e.g. NAVAREA XIX 32/26)
    r"|\d+/\d+"  # plain number/year
    r"|THIS (?:MSG|MESSAGE) \d{6}Z [A-Z]{3} \d{2}"  # DTG form: DDHHMMZ MON YY
    r"|THIS (?:MSG|MESSAGE) \d{6} UTC [A-Z]{3} \d{2}"  # DTG without Z + UTC
    r"|THIS (?:MSG|MESSAGE) \d{6}UTC [A-Z]{3} \d{2}"  # DTG no-space UTC: DDHHMMUTC MON YY
    r"|THIS (?:MSG|MESSAGE) \d{6}Z [A-Z]{3}"  # DTG form without year: DDHHMMZ MON
    r"|THIS (?:MSG|MESSAGE) \d{6} UTC [A-Z]{3}"  # DTG without year: DDHHMM UTC MON
    r"|THIS (?:MSG|MESSAGE) \d{6}UTC [A-Z]{3}"  # DTG without year, no-space UTC: DDHHMMUTC MON
    r"|THIS (?:MSG|MESSAGE) \d{2} [A-Z]{3} (?:\d{2}|\d{4})"  # date only: DD MON YY/YYYY
    r"|THIS (?:MSG|MESSAGE) \d{2} [A-Z]{3}"  # date only without year: DD MON
    r"|THIS \d{2} [A-Z]{3} (?:\d{2}|\d{4})"  # bare THIS DD MON YY (no MSG/MESSAGE)
    r"|THIS (?:MSG|MESSAGE)"  # bare self-cancel without date
    r")"
)

# Bare self-cancel DTG variants that omit "THIS MSG", for example:
#   CANCEL 212215Z APR 16
#   CANCEL 242100 UTC APR
RE_CANCEL_BARE_DTG = re.compile(
    r"\bCANCEL\s+" r"((\d{2})(\d{2})(\d{2})(?:Z| ?UTC)\s+([A-Z]{3})(?:\s+(\d{2}))?)\b",
    re.IGNORECASE,
)

RE_CANCEL_THIS_VARIANT_DTG = re.compile(
    r"\bCANCEL\s+(?:THIS(?:\s+(?:MSG|MESSAGE|WARNING))?|THE\s+MSG)\s+"
    r"((\d{2})(\d{2})(\d{2})(?:Z| ?UTC)\s+([A-Z]{3})(?:\s+(\d{2}))?)\b",
    re.IGNORECASE,
)

## PRIPS (Coastal warnings)
# This is a sample of prips

#   ПРИП АРХАНГЕЛЬСК 74 КАРТА  10100
#   БЕЛОЕ И БАРЕНЦЕВО  МОРЯ
#   1. СПЕЦИАЛЬНЫЕ РАБОТЫ 23 ПО 26 СЕНТ
#   0700 ДО 1200 И 1600 ДО 2000
#   РАЙОНЕ ЗАПРЕТНОМ ДЛЯ ПЛАВАНИЯ
#   68-30.0С 041-35.0В
#   68-01.0C 044-12.0В
#   ДАЛЕЕ ПО БЕРЕГОВОЙ ЛИНИИ ДО
#   67-45.0С 044-10.0В
#   66-00.0С 040-40.0В
#   66-05.0С 040-25.0В
#   66-30.0С 040-36.0В
#   ДАЛЕЕ ПО БЕРЕГОВОЙ ЛИНИИ ДО
#   67-27.0С 041-02.0В
#   2. ОТМ ЭТОТ НР 262100 СЕНТ=
#   181200 МСК ГС-
#   НННН

#   ПРИП АРХАНГЕЛЬСК 62 КАРТА  19030
#   ПОРТ АРХАНГЕЛЬСК
#   СВЕТЯЩИЕ БУИ ВЫСТАВЛЕНЫ В
#   1. ВОСТОЧНЫЙ 64-31-22.0С 040-28-36.6В
#   2. ЗАПАДНЫЙ 64-30-57.8С 040-27-28.4В=
#   141000 МСК ГС-
#   НННН


PRIP_BLOCK = re.compile(
    r"(ПРИП (МУРМАНСК|АРХАНГЕЛЬСК|ЗАПАД) (\d+)(?: КАРТА)?(?:\s+(\d{4}))?\s+(.+?))\n(?:НННН|NNNN|HHHH)?\s*$",
    re.DOTALL | re.IGNORECASE,
)

# Parse the PRIP header
#
# Sample headers (long form from Murmansk, short form from Arkhangelsk):
#  ПРИП МУРМАНСК 291/25 КАРТА 13004 МОТОВСКИЙ ЗАЛИВ ГУБА ЭЙНА
#  ПРИП АРХАНГЕЛЬСК 11/26 Карта 16007
#  ПРИП АРХАНГЕЛЬСК 6/26 карта16022          (no space before chart number)
#  ПРИП АРХАНГЕЛЬСК 3/26 книга 3030          (uses книга instead of карта)

PRIP_HEADER = re.compile(
    r"ПРИП (МУРМАНСК|АРХАНГЕЛЬСК|ЗАПАД) (\d+)/(\d{2})\s*(?:КАРТЫ|КАРТА|КНИГА|КНИГИ)?\s*(\d+(?:\s+\d+)*)?(?:\s+(.+))?",
    re.IGNORECASE,
)

# PRIP helpers
RE_PRIP_BLOCK = PRIP_BLOCK
RE_CANCEL_LINE = re.compile(r"^\s*(?:CANCEL|ОТМ)\b", re.IGNORECASE | re.MULTILINE)

# Russian month name -> English 3-letter abbreviation
_RU_MONTH_MAP: Dict[str, str] = {
    "ЯНВ": "JAN",
    "ЯНВА": "JAN",
    "ФЕВ": "FEB",
    "ФЕВР": "FEB",
    "МАРТ": "MAR",
    "МАР": "MAR",
    "АПР": "APR",
    "АПРЕ": "APR",
    "МАЙ": "MAY",
    "МАЯ": "MAY",
    "ИЮНЬ": "JUN",
    "ИЮН": "JUN",
    "ИЮЛЬ": "JUL",
    "ИЮЛ": "JUL",
    "АВГ": "AUG",
    "АВГА": "AUG",
    "АВГУСТА": "AUG",
    "СЕНТ": "SEP",
    "СЕН": "SEP",
    "ОКТ": "OCT",
    "ОКТЯ": "OCT",
    "НОЯБ": "NOV",
    "НОЯ": "NOV",
    "ДЕК": "DEC",
    "ДЕКА": "DEC",
}


_RU_MONTH = "(?:" + "|".join(_RU_MONTH_MAP) + ")"
_ACTIVITY_RU = re.compile(
    rf"\b(\d{{1,2}})({_CLOCK})?(?: ({_RU_MONTH}))? (?:ПО|ДО) "
    rf"(\d{{1,2}})({_CLOCK})? ({_RU_MONTH})(?: 20(\d{{2}})(?! ДО \d{{4}}))?\b"
)
_OTHER_RU_DATE = re.compile(rf"\b\d{{1,2}}(?:{_CLOCK})? {_RU_MONTH}\b")


def _ru_month_to_en(ru: str) -> Optional[str]:
    """Convert a Russian month abbreviation to English 3-letter form."""
    return _RU_MONTH_MAP.get(ru.upper())


# Pattern to capture Russian PRIP self-cancellation dates from body text.
# Matches: ОТМ ЭТОТ НР DDHHMM MONTH[=] or ОТМ ЭТОТ НР DD MONTH [YEAR][=]
RE_PRIP_SELF_CANCEL = re.compile(
    r"ОТМ\s+ЭТОТ\s+(?:НР|ПУНКТ)\s+(\d{2,6})\s+([\u0400-\u04FF]{2,7})(?:\s+(\d{2,4}))?[=\s]*",
    re.IGNORECASE,
)

# Russian PRIP broadcast header: "МУРМАНСК 01 22/08 1500="
RE_PRIP_BROADCAST_HEADER = re.compile(
    r"^(?:МУРМАНСК|АРХАНГЕЛЬСК|ЗАПАД)\s+\d+\s+(\d{2})/(\d{2})\s+(\d{2})(\d{2})=",
    re.MULTILINE,
)
RE_PRIP_PEREDAVAT = re.compile(r"ПЕРЕДАВАТЬ\s+(\d+)\s+СУТОК")

# Expanded PRIP cancellation recognition:
#  - plain X/Y (e.g. 47/18)
PRIP_CANCEL_PATTERN = re.compile(
    r"ОТМ ("  # capture the target only
    r"\d+/\d+"  # plain number/year
    r")"
)


def _circle_ring(
    center: Tuple[float, float], radius_nm: float, circle_segments: int
) -> List[Tuple[float, float]]:
    """Create a lon/lat ring approximating a circle around center.

    Uses a simple NM-to-degrees conversion (lat) with lon scaled by cos(lat).
    """
    lat_c, lon_c = center
    segments = max(8, circle_segments)
    ring: List[Tuple[float, float]] = []
    deg_lat = radius_nm / 60.0
    cos_lat = math.cos(math.radians(lat_c)) or 1e-9
    deg_lon = deg_lat / cos_lat
    for i in range(segments):
        theta = 2 * math.pi * (i / segments)
        dy = math.sin(theta) * deg_lat
        dx = math.cos(theta) * deg_lon
        ring.append((lon_c + dx, lat_c + dy))
    ring.append(ring[0])
    return ring


def _normalize_geom(geom, invalid: Optional[List[str]] = None, label: str = "Source geometry", *, retain_ring: bool = False):
    if geom is None or geom.is_empty:
        return None
    if not geom.is_valid:
        if retain_ring:
            if invalid is not None:
                invalid.append(f"{label}: {explain_validity(geom)}; source ring retained")
            return geom
        if invalid is not None:
            invalid.append(f"{label}: invalid {geom.geom_type} before repair: {explain_validity(geom)}")
        if _make_valid is not None:
            geom = _make_valid(geom)
        else:
            geom = geom.buffer(0)
    if geom.is_empty:
        return None
    if geom.geom_type == "GeometryCollection":
        geom = unary_union([g for g in geom.geoms if not g.is_empty])
        if geom.is_empty:
            return None
    if invalid is not None and not geom.is_valid:
        invalid.append(f"{label}: invalid output {geom.geom_type}: {explain_validity(geom)}")
    return geom


def _to_geojson_lists(obj):
    if isinstance(obj, tuple):
        return [_to_geojson_lists(v) for v in obj]
    if isinstance(obj, list):
        return [_to_geojson_lists(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _to_geojson_lists(v) for k, v in obj.items()}
    return obj


def _ensure_closed_ring(
    coords: List[Tuple[float, float]],
) -> List[Tuple[float, float]]:
    """Return a polygon ring with first point repeated at the end."""
    if len(coords) < 3:
        return coords
    closed_coords = list(coords)
    if closed_coords[0] != closed_coords[-1]:
        closed_coords.append(closed_coords[0])
    return closed_coords


def _build_shapely_geometry(
    geometry: Optional[str],
    coords: List[Tuple[float, float]],
    radius: Optional[float],
    circle_segments: int,
):
    if not coords:
        return None
    geom_type = (geometry or "").lower()
    if geom_type == "circle" and radius and len(coords) >= 1:
        ring = _circle_ring(coords[0], radius, circle_segments)
        geom = Polygon(ring)
        return geom
    if geom_type == "linestring" and len(coords) >= 2:
        geom = LineString([(lon, lat) for (lat, lon) in coords])
        return geom
    if geom_type == "multipoint" and len(coords) >= 2:
        geom = MultiPoint([(lon, lat) for (lat, lon) in coords])
        return geom
    if geom_type == "polygon" and len(coords) >= 3:
        closed_coords = _ensure_closed_ring(coords)
        geom = Polygon([(lon, lat) for (lat, lon) in closed_coords])
        return geom
    # Default / point
    lat, lon = coords[0]
    geom = Point(lon, lat)
    return geom


def _coordinate_geometry_issues(label: str, issues: List[Dict[str, str]], corrections: List[Dict[str, Any]]) -> List[str]:
    return [
        f"{label}: omitted coordinate {issue['token']} ({issue['message']})"
        for issue in issues if issue["type"] == "coordinate_parse"
    ] + [
        f"{label}: corrected {fix['axis']} {fix['before']} to {fix['after']} ({fix['reason']})"
        for fix in corrections
    ]


# --- Data container ---
@dataclass
class NavwarnMessage:
    dtg: Optional[datetime]
    raw_dtg: str
    msg_id: Optional[str]
    coordinates: List[Tuple[float, float]] = field(default_factory=list)
    inforce_warnings: List[str] = field(default_factory=list)
    cancellations: List[str] = field(default_factory=list)
    hazard_type: Optional[str] = None
    geometry: Optional[str] = (
        None  # point, linestring, polygon, circle, multipoint, or geometrycollection
    )
    radius: Optional[float] = None  # miles / NM (unit ambiguous in source)
    groups: List[List[Tuple[float, float]]] = field(default_factory=list)
    body: str = ""
    year: Optional[int] = None  # four-digit year inferred from msg_id or dtg
    cancel_date: Optional[str] = None  # structured cancel date from XML
    parse_issues: List[Dict[str, str]] = field(default_factory=list)
    corrections: List[Dict[str, Any]] = field(default_factory=list)
    coordinates_extracted: int = 0
    cancelled_by: Optional[str] = None  # incoming reference from source metadata

    # --- Validity helpers ---
    def _parse_from_to_period(self) -> "Tuple[Optional[str], Optional[str]]":
        """Parse 'FROM DDMON[YY] TO DDMON[YY]' from body, returning (from_iso, until_iso)."""
        if not self.body:
            return None, None
        m = FROM_TO_PERIOD_PATTERN.search(self.body.upper())
        if not m:
            return None, None
        month_map = {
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
        from_day = int(m.group(1))
        from_mon = month_map.get(m.group(2))
        from_yr2 = m.group(3)
        to_day = int(m.group(4))
        to_mon = month_map.get(m.group(5))
        to_yr2 = m.group(6)
        if not from_mon or not to_mon:
            return None, None
        # Resolve years: prefer explicit; fall back to each other; then message year
        base_year = (self.dtg.year if self.dtg else None) or self.year
        if to_yr2 is not None:
            to_year = 2000 + int(to_yr2)
        elif base_year:
            to_year = base_year
        else:
            return None, None
        if from_yr2 is not None:
            from_year = 2000 + int(from_yr2)
        elif from_mon > to_mon:
            from_year = to_year - 1
        else:
            from_year = to_year
        try:
            from_dt = datetime(from_year, from_mon, from_day, tzinfo=timezone.utc)
            to_dt = datetime(to_year, to_mon, to_day, tzinfo=timezone.utc)
        except ValueError:
            return None, None
        return from_dt.isoformat(), to_dt.isoformat()

    def _parse_dtg_range_period(self) -> "Tuple[Optional[str], Optional[str]]":
        """Parse 'DDHHMM[Z|UTC] MON [YY] TO/THRU DDHHMM[Z|UTC] MON [YY]' from body."""
        if not self.body:
            return None, None
        m = DTG_RANGE_PATTERN.search(self.body.upper())
        if not m:
            return None, None
        month_map = {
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
        from_day, from_hour, from_min = (
            int(m.group(1)),
            int(m.group(2)),
            int(m.group(3)),
        )
        from_mon = month_map.get(m.group(4))
        from_yr2 = m.group(5)
        to_day, to_hour, to_min = int(m.group(6)), int(m.group(7)), int(m.group(8))
        to_mon = month_map.get(m.group(9))
        to_yr2 = m.group(10)
        if not from_mon or not to_mon:
            return None, None
        base_year = (self.dtg.year if self.dtg else None) or self.year
        if to_yr2 is not None:
            to_year = 2000 + int(to_yr2)
        elif base_year:
            to_year = base_year
        else:
            return None, None
        if from_yr2 is not None:
            from_year = 2000 + int(from_yr2)
        elif from_mon > to_mon:
            from_year = to_year - 1
        else:
            from_year = to_year
        try:
            from_dt = datetime(
                from_year, from_mon, from_day, from_hour, from_min, tzinfo=timezone.utc
            )
            to_dt = datetime(
                to_year, to_mon, to_day, to_hour, to_min, tzinfo=timezone.utc
            )
        except ValueError:
            return None, None
        return from_dt.isoformat(), to_dt.isoformat()

    def _parse_prip_broadcast_header(self) -> Optional[datetime]:
        """Extract issue datetime from a Russian PRIP broadcast header (DD/MM HHMM)."""
        if not self.body or not self.year:
            return None
        m = RE_PRIP_BROADCAST_HEADER.search(self.body)
        if not m:
            return None
        day, month, hh, mm = (
            int(m.group(1)),
            int(m.group(2)),
            int(m.group(3)),
            int(m.group(4)),
        )
        # МСК = UTC+3; subtract 3h when Moscow time is mentioned in the message
        tz_offset_h = 3 if "МСК" in self.body else 0
        try:
            dt = datetime(self.year, month, day, hh, mm, tzinfo=timezone.utc)
            return dt - timedelta(hours=tz_offset_h)
        except ValueError:
            return None

    def _compute_valid_from(self) -> Optional[str]:
        """Return ISO-8601 valid_from string."""
        if self.dtg:
            dt = self.dtg
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.isoformat()
        # FROM date is a fallback when no DTG is available
        from_iso, _ = self._parse_from_to_period()
        if from_iso:
            return from_iso
        from_iso, _ = self._parse_dtg_range_period()
        if from_iso:
            return from_iso
        broadcast_dt = self._parse_prip_broadcast_header()
        if broadcast_dt:
            return broadcast_dt.isoformat()
        # 1 week before cancellation as a last-resort approximation
        if self.cancel_date:
            try:
                cancel_dt = datetime.fromisoformat(self.cancel_date)
                return (cancel_dt - timedelta(days=7)).isoformat()
            except ValueError:
                pass
        if self.year:
            return datetime(self.year, 1, 1, tzinfo=timezone.utc).isoformat()
        return None

    def _self_cancel_until(self) -> Optional[str]:
        """Extract an explicit self-cancellation time, not an activity end date.

        Looks for 'THIS MSG' / 'THIS MESSAGE' / 'THIS' entries in
        cancellations and parses the embedded DTG.  When the year is
        omitted, it is inferred from the message's own dtg or year.
        """
        month_map = {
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

        def _infer_year(month: int) -> Optional[int]:
            """Best-effort year for yearless cancel dates."""
            if self.dtg:
                # If cancel month is before issue month, assume next year
                base = self.dtg.year
                if month < self.dtg.month:
                    return base + 1
                return base
            if self.year:
                return self.year
            return None

        # Search both cancellations list and body text for self-cancel patterns
        sources = list(self.cancellations)
        if self.body:
            for line in re.split(r"[.\n]", self.body.upper()):
                if "THIS MSG" in line or "THIS MESSAGE" in line:
                    sources.append(line.strip())
                for m_dtg_var in RE_CANCEL_THIS_VARIANT_DTG.finditer(line):
                    normalized = f"THIS MSG {m_dtg_var.group(1).strip().upper()}"
                    if normalized not in sources:
                        sources.append(normalized)
                for m_dtg in RE_CANCEL_BARE_DTG.finditer(line):
                    token = m_dtg.group(1).strip().upper()
                    if token not in sources:
                        sources.append(token)
            # Also scan for Russian self-cancellation (ОТМ ЭТОТ НР DD MONTH [YY])
            yr_hint = str(self.year)[-2:] if self.year else None
            for m_ru in RE_PRIP_SELF_CANCEL.finditer(self.body):
                digits = m_ru.group(1)
                ru_month_raw = m_ru.group(2)
                yr_raw = m_ru.group(3)
                en_month = _ru_month_to_en(ru_month_raw)
                if not en_month:
                    continue
                if len(digits) == 6:
                    ddhhmm = digits
                elif len(digits) == 2:
                    ddhhmm = digits + "0000"
                else:
                    continue
                yr_2 = yr_raw[-2:] if yr_raw else yr_hint
                if yr_2 is None:
                    continue
                normalized = f"THIS MSG {ddhhmm} UTC {en_month} {yr_2}"
                if normalized not in sources:
                    sources.append(normalized)

        for cancel in sources:
            if not cancel:
                continue
            upper = cancel.upper() if isinstance(cancel, str) else str(cancel).upper()
            # Full DTG: DDHHMM[Z|UTC| UTC] MON YY
            m = re.search(
                r"THIS (?:MSG|MESSAGE) (\d{2})(\d{2})(\d{2})"
                r"(?:Z| ?UTC)? ?([A-Z]{3}) (\d{2})",
                cancel,
            )
            if not m:
                m = re.search(
                    r"\b(\d{2})(\d{2})(\d{2})(?:Z| ?UTC)\s+([A-Z]{3})\s+(\d{2})\b",
                    cancel,
                )
            if m:
                day, hour, minute = (
                    int(m.group(1)),
                    int(m.group(2)),
                    int(m.group(3)),
                )
                mon = month_map.get(m.group(4))
                yr = 2000 + int(m.group(5))
                if mon:
                    try:
                        return datetime(
                            yr,
                            mon,
                            day,
                            hour,
                            minute,
                            tzinfo=timezone.utc,
                        ).isoformat()
                    except ValueError:
                        pass
            # DTG without year: DDHHMM[Z] MON
            m_noy = re.search(
                r"THIS (?:MSG|MESSAGE) (\d{2})(\d{2})(\d{2})(?:Z| ?UTC)? ([A-Z]{3})$",
                cancel,
            )
            if not m_noy:
                m_noy = re.search(
                    r"\b(\d{2})(\d{2})(\d{2})(?:Z| ?UTC)\s+([A-Z]{3})\b$",
                    cancel,
                )
            if m_noy:
                day, hour, minute = (
                    int(m_noy.group(1)),
                    int(m_noy.group(2)),
                    int(m_noy.group(3)),
                )
                mon = month_map.get(m_noy.group(4))
                yr = _infer_year(mon) if mon else None
                if mon and yr:
                    try:
                        return datetime(
                            yr,
                            mon,
                            day,
                            hour,
                            minute,
                            tzinfo=timezone.utc,
                        ).isoformat()
                    except ValueError:
                        pass
            # Date-only with year: DD MON YY
            m2 = re.match(
                r"THIS (?:MSG|MESSAGE)? ?(\d{2}) ([A-Z]{3})" r" (\d{2,4})",
                cancel,
            )
            if m2:
                day = int(m2.group(1))
                mon = month_map.get(m2.group(2))
                yr_raw = int(m2.group(3))
                yr = yr_raw if yr_raw > 99 else 2000 + yr_raw
                if mon:
                    try:
                        return datetime(
                            yr,
                            mon,
                            day,
                            tzinfo=timezone.utc,
                        ).isoformat()
                    except ValueError:
                        pass
            # Date-only without year: DD MON
            m3 = re.match(
                r"THIS (?:MSG|MESSAGE)? ?(\d{2}) ([A-Z]{3})$",
                cancel,
            )
            if m3:
                day = int(m3.group(1))
                mon = month_map.get(m3.group(2))
                yr = _infer_year(mon) if mon else None
                if mon and yr:
                    try:
                        return datetime(
                            yr,
                            mon,
                            day,
                            tzinfo=timezone.utc,
                        ).isoformat()
                    except ValueError:
                        pass
        return None

    def _compute_valid_until(self) -> Optional[str]:
        return self.cancel_date or self._self_cancel_until() or self._activity_end()

    def _activity_end(self) -> Optional[str]:
        _, until_iso = self._parse_from_to_period()
        if until_iso:
            return until_iso
        _, until_iso = self._parse_dtg_range_period()
        if until_iso:
            return until_iso
        # ПЕРЕДАВАТЬ N СУТОК: broadcast header date + N days
        broadcast_dt = self._parse_prip_broadcast_header()
        if broadcast_dt:
            m_ped = RE_PRIP_PEREDAVAT.search(self.body or "")
            if m_ped:
                return (broadcast_dt + timedelta(days=int(m_ped.group(1)))).isoformat()
        return None

    def _validity_properties(self) -> dict:
        self_end = self._self_cancel_until()
        end = self.cancel_date or self_end or self._activity_end()
        return {
            "valid_from": self._compute_valid_from(),
            "valid_until": end,
            "cancelled_by": self.cancelled_by or ("self" if self_end and self_end == end else None),
            **activity_dates(self.body, self.year, self.dtg),
        }

    def geojson_geometry(self, circle_segments: int = 72) -> Optional[dict]:
        """Return a GeoJSON geometry object derived from parsed coordinates & geometry metadata.

        circle: approximated as a Polygon with given number of segments (>=8) around center point (first coord).
        linestring: LineString of provided coordinate sequence.
        polygon: Polygon (single outer ring) closing the ring if necessary.
        geometrycollection: independent hazard areas, including mixed boundary types.
        point (or fallback): Point (first coordinate) or empty Point when none.
        """
        return self._geojson_geometry(circle_segments, [])

    def _geojson_geometry(self, circle_segments: int, invalid: List[str]) -> Optional[dict]:
        coords = self.coordinates or []
        if not coords:
            return None  # null geometry for info-only
        if self.geometry == "polygon" and len(self.groups) == 1 and self.groups[0] != coords:
            if (_labelled_perimeters(self.body) or _published_area_groups(self.body)
                    or _radius_area_groups(self.body)):
                coords = self.groups[0]
        if self.geometry == "geometrycollection":
            parts = []
            for _, geom, reasons in self._group_geometries():
                invalid.extend(reasons)
                if geom is not None:
                    parts.append(geom)
            return {"type": "GeometryCollection", "geometries": parts}
        geom = _build_shapely_geometry(
            geometry=self.geometry,
            coords=coords,
            radius=self.radius,
            circle_segments=circle_segments,
        )
        rings = _bare_danger_rings(self.body) if self.geometry == "polygon" and len(self.groups) == 1 else []
        name = rings[0][0] if len(rings) == 1 and rings[0][1] == coords else None
        published = _published_area_groups(self.body) if self.geometry == "polygon" else []
        retain_ring = name is not None or len(published) == 1 and published[0] == coords
        geom = _normalize_geom(geom, invalid, name or self.msg_id or "Source geometry", retain_ring=retain_ring)
        if geom is None:
            return None
        return _to_geojson_lists(mapping(geom))

    def geometry_inference_properties(self) -> dict:
        if coastal := _coastal_sections(self.body):
            return {"geometry_inference": "; ".join(note for _, note in coastal)}
        if self.geometry == "polygon":
            edge = _coastal_area_edge(self.body, self.coordinates)
            if edge:
                return {"geometry_approximation": f"Coastline from {edge[0]} to {edge[1]} drawn as a straight segment"}
        if self.geometry == "geometrycollection" and _inferred_rectangle_groups(self.body):
            return {"geometry_inference": "disjoint_rectangles_from_unmarked_vertex_list"}
        return {}

    def _source_geometry_issues(self, inference: dict) -> Dict[Optional[int], List[str]]:
        reasons: Dict[Optional[int], List[str]] = {}
        if inference.get("geometry_inference") == "disjoint_rectangles_from_unmarked_vertex_list":
            ring = Polygon([(lon, lat) for lat, lon in self.coordinates])
            reasons[None] = [f"Combined A-H boundary: {explain_validity(ring)}; split into A-D and E-H"]
        sections = _lettered_area_sections(self.body)
        labels = re.findall(r"(?im)^[ \t]*([A-Z])\.[ \t]*\r?$", self.body)
        if not sections:
            headers = list(_NAMED_HAZARD_HEADER.finditer(self.body))
            sections = _NAMED_HAZARD_HEADER.split(self.body)[1:]
            labels = [h.group().strip().rstrip(":") for h in headers]
        assigned = []
        if len(sections) == len(self.groups) == len(labels):
            for idx, (section, label) in enumerate(zip(sections, labels)):
                _, issues, corrections, _ = parse_coordinates_with_metadata(section)
                entries = _coordinate_geometry_issues(f"Area {label}" if len(label) == 1 else label, issues, corrections)
                if entries:
                    reasons[idx] = entries
                assigned.extend(issues + corrections)
        remaining = _coordinate_geometry_issues(
            self.msg_id or "Source geometry",
            [issue for issue in self.parse_issues if issue not in assigned],
            [fix for fix in self.corrections if fix not in assigned],
        )
        if remaining:
            reasons.setdefault(None, []).extend(remaining)
        return reasons

    def to_geojson_feature(self) -> dict:
        inference = self.geometry_inference_properties()
        invalid = [s for group in self._source_geometry_issues(inference).values() for s in group]
        geom = self._geojson_geometry(72, invalid)
        category, title = classify_category(self.hazard_type)
        return {
            "type": "Feature",
            "id": self.msg_id or None,
            "geometry": geom,
            "properties": {
                "dtg": self.dtg.isoformat() if self.dtg else None,
                "raw_dtg": self.raw_dtg,
                "msg_id": self.msg_id,
                "year": self.year,
                "inforce_warnings": self.inforce_warnings,
                "cancellations": [
                    c for c in self.cancellations if not c.upper().startswith("THIS")
                ],
                "hazard_type": self.hazard_type,
                "category": category,
                "title": title,
                "geometry_kind": self.geometry,
                **inference,
                **({"invalid_geometries": invalid} if invalid else {}),
                "radius_nm": self.radius,
                "body": self.body,
                "cancel_date": self.cancel_date,
                **self._validity_properties(),
                "corrections": self.corrections,
            },
        }

    def _group_geometries(self):
        sections = _lettered_area_sections(self.body) if self.geometry == "geometrycollection" else []
        named_rings = _bare_danger_rings(self.body) if self.geometry == "geometrycollection" else []
        published = _published_area_groups(self.body) if self.geometry == "geometrycollection" else []
        for idx, grp in enumerate(self.groups):
            if not grp:
                yield idx, None, [f"Area {idx + 1}: no valid vertices; geometry omitted"]
                continue
            closed_grp = grp
            if len(grp) >= 3:
                if sections and parse_coordinates_with_metadata(sections[idx])[1]:
                    group_geom_type = "linestring"
                elif self.geometry == "polygon":
                    group_geom_type = "polygon"
                    closed_grp = _ensure_closed_ring(grp)
                elif self.geometry == "linestring":
                    group_geom_type = "linestring"
                else:
                    # Default to polygon for grouped 3+ coordinate areas.
                    group_geom_type = "polygon"
                    closed_grp = _ensure_closed_ring(grp)
            elif len(grp) == 2:
                group_geom_type = "linestring"
            elif len(grp) == 1:
                group_geom_type = "point"
            else:
                continue
            geom = _build_shapely_geometry(
                geometry=group_geom_type,
                coords=closed_grp,
                radius=None,
                circle_segments=72,
            )
            invalid: List[str] = []
            name = named_rings[idx][0] if named_rings and named_rings[idx][1] == grp else None
            retain_ring = name is not None or (idx < len(published) and published[idx] == grp)
            geom = _normalize_geom(geom, invalid, name or f"Area {idx + 1}", retain_ring=retain_ring)
            yield idx, _to_geojson_lists(mapping(geom)) if geom is not None else None, invalid

    def to_geojson_features(self) -> List[dict]:
        # If no groups or only one group or a circle, fallback to single feature
        if not self.groups or len(self.groups) <= 1 or self.geometry == "circle":
            return [self.to_geojson_feature()]
        feats: List[dict] = []
        validity = self._validity_properties()
        inference = self.geometry_inference_properties()
        reasons = self._source_geometry_issues(inference)
        parts = list(self._group_geometries())
        coastal = _coastal_sections(self.body) if "geometry_inference" in inference else []
        shared = list(reasons.get(None, []))
        for idx, geometry, invalid in parts:
            if geometry is None:
                shared.extend(reasons.get(idx, []))
                shared.extend(invalid)
        for idx, geometry, invalid in parts:
            if geometry is None:
                continue
            diagnostics = shared + reasons.get(idx, []) + invalid
            category, title = classify_category(self.hazard_type)
            feats.append(
                {
                    "type": "Feature",
                    "id": f"{self.msg_id or 'MSG'}#grp{idx+1}",
                    "geometry": geometry,
                    "properties": {
                        "parent_id": self.msg_id,
                        "group_index": idx + 1,
                        **({"geometry_inference": coastal[idx][1]} if coastal else inference),
                        **({"invalid_geometries": diagnostics} if diagnostics else {}),
                        **({"parse_issues": self.parse_issues} if self.parse_issues else {}),
                        "dtg": self.dtg.isoformat() if self.dtg else None,
                        "raw_dtg": self.raw_dtg,
                        "year": self.year,
                        "inforce_warnings": self.inforce_warnings,
                        "hazard_type": self.hazard_type,
                        "category": category,
                        "title": title,
                        "body": self.body,
                        "cancel_date": self.cancel_date,
                        **validity,
                        "cancellations": [
                            c for c in self.cancellations if not c.upper().startswith("THIS")
                        ],
                        "corrections": self.corrections,
                    },
                }
            )
        return feats or [self.to_geojson_feature()]

    @classmethod
    def from_text(cls, dtg_str: str, body: str) -> "NavwarnMessage":
        """Factory method: build a NavwarnMessage from raw DTG + message body."""
        dtg = parse_dtg(dtg_str)
        # Sanitize raw_dtg: only keep it if it actually looks like a DTG.
        # Otherwise try to extract one from the body text.
        if DTG_PATTERN.fullmatch(dtg_str.strip()):
            raw_dtg = dtg_str
        else:
            m = DTG_PATTERN.search(dtg_str) or DTG_PATTERN.search(body)
            raw_dtg = m.group(1) if m else dtg_str if len(dtg_str) <= 30 else ""
        msg_id = parse_msg_id(body)
        coords, parse_issues, corrections, extracted = parse_coordinates_with_metadata(
            body
        )
        repeated_body = _first_repeated_warning(body, msg_id)
        if repeated_body is not None:
            coords, _, _, _ = parse_coordinates_with_metadata(repeated_body)
        cancels = parse_cancellations(body)
        hazard = classify_hazard(body)
        geometry, radius = analyze_geometry(body, coords)
        groups = parse_coordinate_groups(repeated_body if repeated_body is not None else body)
        year = extract_year(msg_id, dtg)
        return cls(
            dtg=dtg,
            raw_dtg=raw_dtg,
            msg_id=msg_id,
            coordinates=coords,
            cancellations=cancels,
            hazard_type=hazard,
            geometry=geometry,
            radius=radius,
            groups=groups,
            body=body,
            year=year,
            parse_issues=parse_issues,
            corrections=corrections,
            coordinates_extracted=extracted,
        )

    @classmethod
    def prip_from_text(cls, prip_header: str, prip_str: str) -> "NavwarnMessage":
        """Factory method: build a NavwarnMessage from raw DTG + message body."""
        # dtg = prip_parse_dtg(prip_header)
        area, msg_id, year, maps, details = parse_prip_header(prip_header)
        coords, parse_issues, corrections, extracted = parse_coordinates_with_metadata(
            prip_str
        )
        cancels = prip_parse_cancellations(prip_str, year=year)
        hazard = classify_hazard(prip_str)
        geometry, radius = analyze_geometry(prip_str, coords)
        groups = parse_coordinate_groups(prip_str)
        area_map = {
            "МУРМАНСК": "MURMANSK",
            "АРХАНГЕЛЬСК": "ARKHANGELSK",
            "ЗАПАД": "WEST",
        }
        body_strip = re.sub(r"\n{2,}", "\n", prip_str.replace("\r", "\n"))
        return cls(
            dtg=None,
            raw_dtg=prip_header,
            msg_id=f"PRIP {area_map.get(area)} {msg_id}/{year}",
            coordinates=coords,
            cancellations=cancels,
            hazard_type=hazard,
            geometry=geometry,
            radius=radius,
            groups=groups,
            body=body_strip.replace("НННН", "").strip(),
            year=(2000 + int(year)) if year and year.isdigit() else None,
            parse_issues=parse_issues,
            corrections=corrections,
            coordinates_extracted=extracted,
        )


# --- Helper functions ---
def parse_dtg(dtg_str: str) -> Optional[datetime]:
    """Parse DTG of form DDHHMMZ MON YY into a datetime (UTC naive).

    Falls back to dateutil if manual parse fails.
    """
    m = re.match(r"^(\d{2})(\d{2})(\d{2})Z ([A-Z]{3}) (\d{2})$", dtg_str.strip())
    if m:
        day, hour, minute, mon_str, year2 = m.groups()
        day = int(day)
        hour = int(hour)
        minute = int(minute)
        year = 2000 + int(year2)
        try:
            month = datetime.strptime(mon_str, "%b").month
            return datetime(year, month, day, hour, minute)
        except ValueError:
            pass
    # Fallback — only try dateutil on short, DTG-like strings to avoid
    # extracting spurious dates from arbitrary message text.
    if len(dtg_str.strip()) <= 30:
        try:
            return dtparser.parse(dtg_str, dayfirst=True, yearfirst=False)
        except Exception:
            return None
    return None


def parse_msg_id(body: str) -> Optional[str]:
    match = MSG_ID_PATTERN.search(body)
    if match:
        return match.group(1)
    # Sometimes the identifier is the very first line with trailing spaces not included in body (fallback path)
    first_line = body.splitlines()[0].strip() if body.strip() else ""
    m2 = MSG_ID_PATTERN.match(first_line)
    if m2:
        return m2.group(1)
    return None


def coord_to_decimal(coord: str) -> Optional[float]:
    """Convert coordinate token to signed decimal degrees.

    Supports:
      - DM:  DD-MMH or DD-MM.mmH (minutes may be integer or decimal)
      - DMS: DD-MM-SSH or DD-MM-SS.ssH (seconds may be integer or decimal)
    where H is hemisphere N/S/E/W.
    """
    # Normalize
    token = coord.strip().upper().replace(",", ".")

    # DMS first: degrees-minutes-seconds
    m_dms = re.match(r"^(\d+)-(\d+)-(\d+(?:\.\d+)?)([NSEW])$", token)
    if m_dms:
        deg_s, min_s, sec_s, hemi = m_dms.groups()
        deg_i = int(deg_s)
        min_i = int(min_s)
        sec_f = float(sec_s)
        decimal = deg_i + (min_i / 60.0) + (sec_f / 3600.0)
    else:
        # DM: degrees-minutes (minutes can be integer or decimal)
        m_dm = re.match(r"^(\d+)-(\d+(?:\.\d+)?)([NSEW])$", token)
        if not m_dm:
            return None
        deg_s, min_s, hemi = m_dm.groups()
        deg_i = int(deg_s)
        min_f = float(min_s)
        decimal = deg_i + (min_f / 60.0)

    if hemi in ("S", "W"):
        decimal = -decimal

    return decimal


def _validate_coord_token(token: str, kind: str) -> Optional[str]:
    """Validate token shape/ranges for a single lat/lon coordinate token."""
    token_u = token.strip().upper().replace(",", ".")
    pat = LAT_TOKEN_PATTERN if kind == "lat" else LON_TOKEN_PATTERN
    if not pat.match(token_u):
        return "invalid_format"

    m_dms = re.match(r"^(\d+)-(\d+)-(\d+(?:\.\d+)?)([NSEW])$", token_u)
    if m_dms:
        deg_i = int(m_dms.group(1))
        min_i = int(m_dms.group(2))
        sec_f = float(m_dms.group(3))
    else:
        m_dm = re.match(r"^(\d+)-(\d+(?:\.\d+)?)([NSEW])$", token_u)
        if not m_dm:
            return "invalid_format"
        deg_i = int(m_dm.group(1))
        min_i = int(float(m_dm.group(2)))
        sec_f = 0.0

    max_deg = 90 if kind == "lat" else 180
    if deg_i > max_deg:
        return "degrees_out_of_range"
    if min_i >= 60:
        return "minutes_out_of_range"
    if sec_f >= 60:
        return "seconds_out_of_range"
    return None


def _auto_correct_coord_token(
    token: str,
    kind: str,
) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Apply deterministic high-confidence typo fixes to coord token."""
    token_u = token.strip().upper()
    candidates: List[Tuple[str, str]] = []

    # Common human typo: punctuation where leading minute digit should be.
    # Example: 70-,10-00N -> 70-010-00N.
    if "-," in token_u:
        candidates.append((token_u.replace("-,", "-"), "punctuation_cleanup"))
    if "-." in token_u:
        candidates.append((token_u.replace("-.", "-"), "punctuation_cleanup"))
    if kind == "lat" and re.fullmatch(r"\d{2}\.\d{2}\.0+[NS]", token_u):
        candidates.append((token_u.replace(".", "-", 1), "degree_separator_typo"))

    valid_candidates: List[Tuple[str, str]] = []
    for candidate, rule_id in candidates:
        if _validate_coord_token(candidate, kind) is None:
            dec = coord_to_decimal(candidate)
            if dec is not None:
                valid_candidates.append((candidate, rule_id))

    if len(valid_candidates) != 1:
        return token_u, None

    corrected, rule_id = valid_candidates[0]
    correction = {
        "axis": kind,
        "before": token_u,
        "after": corrected,
        "rule_id": rule_id,
        "reason": "single deterministic punctuation repair",
        "confidence": 1.0,
    }
    return corrected, correction


def _normalize_coordinate_pairs(body: str) -> str:
    body = body.replace("\u00a0", " ")

    def prefix_dm(m: re.Match) -> str:
        return ((" " if body[m.start()-1:m.start()] == "." else "")
                + f"{m[2]}-{m[3]}{m[1].upper()} {m[5].zfill(3)}-{m[6]}{m[4].upper()}"
                + (" " if body[m.end():m.end()+1].isalpha() else ""))

    body = _PREFIX_DM.sub(prefix_dm, body)
    body = _SPACED_SUFFIX_DM.sub(r"\1-\2 \3-\4", body)
    body = _COMPACT_SUFFIX_LON.sub(r"\1 \2-\3\4", body)
    body = _COMPACT_SUFFIX_PAIR.sub(r"\1-\2\3 \4-\5\6", body)
    body = _SEPARATED_SUFFIX_LON.sub(
        lambda m: f"{m[1]} {m[2].zfill(3)}-{m[3]}{m[4]}", body
    )
    body = _FLEX_SUFFIX_PAIR.sub(
        lambda m: f"{m[1]}-{m[2]}{m[3]} {m[4].zfill(3)}-{m[5]}{m[6]}", body
    )
    body = _SPACED_SUFFIX_HEMISPHERES.sub(r"\1\2 \3\4", body)
    body = _SPACED_PREFIX_PAIR.sub(r"\1\2-\3 \4\5-\6", body)
    body = _PREFIX_COORD_PAIR.sub(lambda m: f"{m[2]}{m[1].upper()} {m[4]}{m[3].upper()}", body)
    if _NUMBERED_SHAPE_HEADER.search(body) and re.search(r"\b(?:STAGE|CIRCLE WITH)\b", body, re.I):
        body = re.sub(r"\b(\d{2})(\d{2}[.,]\d+[NS])\s*-\s*(\d{3})(\d{2}[.,]\d+[EW])\b",
                      r"\1-\2 \3-\4", body, flags=re.I)
        body = re.sub(rf"({_LAT_PART}[NS][ \t]+)(\d{{2}}-\d{{2}}[.,]\d+[EW])\b",
                      r"\g<1>0\2", body, flags=re.I)
    return _SPACED_LON_PAIR.sub(r"\1\2-\3", body)


def _extract_coordinate_pair_tokens(body: str) -> List[Tuple[str, str]]:
    """Extract candidate lat/lon token pairs from free text."""
    translit_map = str.maketrans({"С": "N", "Ю": "S", "В": "E", "З": "W"})
    norm_body = _normalize_coordinate_pairs(body.translate(translit_map))
    tokens = [m.group(0).upper() for m in COORD_TOKEN_PATTERN.finditer(norm_body)]
    pairs: List[Tuple[str, str]] = []
    i = 0
    while i < len(tokens) - 1:
        t0 = tokens[i]
        t1 = tokens[i + 1]
        if t0[-1] in ("N", "S") and t1[-1] in ("E", "W"):
            pairs.append((t0, t1))
            i += 2
            continue
        i += 1
    return pairs


_RIG_LIST_HEADING = re.compile(
    r"(?:^[^\S\n]*(?:\d+[.)][^\S\n]*)?RIG[ -]?LIST\b"
    r"|\bRIG[ -]?LIST(?=[.:]?\s+CORRECT\s+AT\b))", re.I | re.M
)
_RIG_LIST_END = re.compile(r"\bNOTES?\s*[:.]|(?:^|\s)(?:\d+[.)]\s*)?CANCEL\b", re.I | re.M)
_RIG_COVERAGE = re.compile(
    r"\b(?:NORTH|SOUTH)\s+OF\s+\d+(?:[.,]\d+)?[NS][.,\s]+"
    r"(?:EAST|WEST)\s+OF\s+\d+(?:[.,]\d+)?[EW]\.?", re.I
)


def parse_coordinates_with_metadata(
    body: str,
    auto_correct: bool = True,
) -> Tuple[
    List[Tuple[float, float]],
    List[Dict[str, str]],
    List[Dict[str, Any]],
    int,
]:
    """Parse coordinates and return parsed values plus validation metadata."""
    heading = _RIG_LIST_HEADING.search(body)
    if not heading:
        return _parse_coordinate_text(body, auto_correct)

    entries = _RIG_LIST_END.split(body[heading.end():], maxsplit=1)[0]
    coverage = _RIG_COVERAGE.search(entries)
    if coverage:
        entries = entries[coverage.end():]
    coords = []
    issues = []
    corrections = []
    extracted = 0
    for line in entries.splitlines():
        line = line.strip()
        if not line or line in {".", ":"}:
            continue
        points, errors, fixes, count = _parse_coordinate_text(line, auto_correct)
        if not count and not re.search(r"CORRECT\s+AT|(?:SEA|OCEAN)\s*[:.]?$", line, re.I):
            errors.append({"severity": "warning", "type": "coordinate_parse", "token": line,
                           "message": "missing_or_malformed_rig_position"})
        coords.extend(points)
        issues.extend(errors)
        corrections.extend(fixes)
        extracted += count
    return coords, issues, corrections, extracted


def _parse_coordinate_text(
    body: str, auto_correct: bool
) -> Tuple[List[Tuple[float, float]], List[Dict[str, str]], List[Dict[str, Any]], int]:
    coords: List[Tuple[float, float]] = []
    issues: List[Dict[str, str]] = []
    corrections: List[Dict[str, Any]] = []
    # A numbered vertex with two longitudes is a malformed pair, not two
    # unrelated tokens. Validate it in place rather than losing it to pairing.
    malformed_vertex = re.compile(
        r"(?im)^[ \t]*\d+\.[ \t]+(\d[\d.,-]*[EW])[ \t]+-[ \t]+(\d[\d.,-]*[EW])[^\S\n]*$"
    )
    for match in malformed_vertex.finditer(body):
        issues.append({
            "severity": "warning", "type": "coordinate_parse",
            "token": match.group(0).strip(), "message": "lat:expected_north_or_south",
        })
    malformed_count = len(issues)
    if re.search(r"(?im)^[ \t]*(?:[A-Z]|\d+)\.\s*[NS]\d", body):
        for line in _normalize_coordinate_pairs(body).splitlines():
            if re.match(r"(?i)^[ \t]*(?:[A-Z]|\d+)\.[ \t]*[NS]\d", line):
                issues.append({"severity": "warning", "type": "coordinate_parse",
                               "token": line.strip(), "message": "malformed_prefixed_vertex"})
                malformed_count += 1
    pairs = _extract_coordinate_pair_tokens(malformed_vertex.sub("", body) if issues else body)

    for lat_token, lon_token in pairs:
        cur_lat = lat_token
        cur_lon = lon_token
        pair_errors: List[str] = []

        lat_issue = _validate_coord_token(cur_lat, "lat")
        if lat_issue and auto_correct:
            fixed_lat, correction = _auto_correct_coord_token(cur_lat, "lat")
            if correction is not None:
                cur_lat = fixed_lat
                corrections.append(correction)
                lat_issue = _validate_coord_token(cur_lat, "lat")
        if lat_issue:
            pair_errors.append(f"lat:{lat_issue}")

        lon_issue = _validate_coord_token(cur_lon, "lon")
        if lon_issue and auto_correct:
            fixed_lon, correction = _auto_correct_coord_token(cur_lon, "lon")
            if correction is not None:
                cur_lon = fixed_lon
                corrections.append(correction)
                lon_issue = _validate_coord_token(cur_lon, "lon")
        if lon_issue:
            pair_errors.append(f"lon:{lon_issue}")

        if pair_errors:
            issues.append(
                {
                    "severity": "warning",
                    "type": "coordinate_parse",
                    "token": f"{lat_token} {lon_token}",
                    "message": "; ".join(pair_errors),
                }
            )
            continue

        lat_dec = coord_to_decimal(cur_lat)
        lon_dec = coord_to_decimal(cur_lon)
        if lat_dec is None or lon_dec is None:
            issues.append(
                {
                    "severity": "warning",
                    "type": "coordinate_parse",
                    "token": f"{lat_token} {lon_token}",
                    "message": "conversion_failed",
                }
            )
            continue
        coords.append((lat_dec, lon_dec))

    return coords, issues, corrections, len(pairs) + malformed_count


def parse_coordinates(body: str) -> List[Tuple[float, float]]:
    coords, _, _, _ = parse_coordinates_with_metadata(body)
    return coords


def _first_repeated_warning(body: str, msg_id: Optional[str]) -> Optional[str]:
    if _RIG_LIST_HEADING.search(body):
        return None
    bare_header = re.search(r"(?im)^[ \t]*(NAVAREA[ \t]+\d+/\d+)\b", body)
    header = bare_header[1] if bare_header else msg_id
    if not header:
        return None
    headers = list(re.finditer(re.escape(header) + r"(?!\d)", body, re.I))
    if len(headers) < 2:
        return None
    sections = [
        body[header.start():headers[i + 1].start() if i + 1 < len(headers) else len(body)]
        for i, header in enumerate(headers)
    ]
    points = [parse_coordinates(section) for section in sections]
    prefixes = []
    for section in sections:
        normalized = _normalize_coordinate_pairs(section).upper()
        matches = list(COORD_PATTERN.finditer(normalized))
        if not matches:
            return None
        prefixes.append(" ".join(normalized[:matches[-1].end()].split()))
    if (points[0] and all(section == points[0] for section in points[1:])
            and all(prefix == prefixes[0] for prefix in prefixes[1:])):
        return body[:headers[1].start()]
    return None


_AREA_INTRO = re.compile(
    r"\b(?:AREA\s+DELIMITED\s+BY\s+(?:THE\s+)?FOLLOWING\s+POSITIONS"
    r"|BOUNDED\s+BY\s+THE\s+FOLLOWING\s+COORDINATES\s*:"
    r"|AREA\s+B[O0]UND(?:ED|EED|ET)?\s*(?:BY|OF)?[ \t]*[:;.]*"
    r"(?=\s*(?:(?:[A-Z]|\d{1,2})\.[ \t]*)?\d{2,3}-)"
    r"|AN AREA WITHIN THE FOLLOWING COORDINATES:(?=\s+1\.\s+\d{2}-)"
    r"|(?:ESTABLISHED|AREA)\s+WITHIN\s+(?:THE\s+)?FOLLOWING\s+"
    r"(?:(?P<count>\d+)\s+)?POSITIONS"
    r"|AREA\s+BETWEEN\s+POS(?:ITIONS)?\s*:"
    r"|FOLLOWING\s+(?:DANGER|HAZARD)\s+AREA[ \t]*:?"
    r"(?=\s+(?:A[.:][ \t]*|(?:A|1\.)[ \t]+)\d{2,3}-)"
    r"|FOLLOWING\s+HAZARD\s+AREA[ \t]*:?[^\S\n]*\n(?:[^\S\n]*\n)*"
    rf"(?![^\S\n]*{_LAT_PART}[NS])[^\S\n]*\S[^\n]*$(?=\s+{_LAT_PART}[NS])"
    r"|IN[ \t]+AREA(?=[ \t]*:?[ \t]*\r?\n\s*(?:[A-Z]|\d{1,2})\.[ \t]*\d{2,3}-)"
    r"|(?P<survey>SEISMIC\s+SURVEY\s+IN\s+THE\s+FOLLOWING\s+POSITIONS?\s*:)"
    r"|PRACTICE\s+AREA\s*:)"
    r"|^[ \t]*DANGER[ \t]+AREA[ \t]+\S[^\n]*$"
    r"(?=\s+(?:(?:[A-Z]|\d{1,2})[.:]\s*)?\d{2,3}-)"
    r"|^[ \t]*AREA[ \t]+(?P<defined_area>\d+)[ \t]*:[ \t]*AN\s+AREA\s+DEFINED\s+BY\s+THE\s+FOLLOWING\s+COORDINATES\b"
    r"|(?P<section>^[ \t]*(?:HAZARD[ \t]+)?AREA[ \t]+(?:\d+|ONE|TWO|THREE|FOUR)"
    r"[ \t]*:?[ \t]*$(?:\s+DEFINED\s+BY\s+THE\s+FOLLOWING\s+COORDINATES\b)?)"
    r"|(?P<hazard>\bIN\s+AREA\b)(?=\s+\d{2,3}-)",
    re.I | re.M,
)
_AREA_VERTEX = re.compile(
    rf"[\s.,;:]*(?:(?:[A-Z]|\d{{1,2}})[.:]\s*|[A-Z][ \t]+)?"
    rf"({_LAT_PART}[NS])\s*-?\s*({_LON_PART}[EW])(?:[ \t]*['`])?",
)


def _explicit_area_groups(body: str) -> List[List[Tuple[float, float]]]:
    """Accept only complete vertex lists; do not close tracks or bridge separate areas."""
    text = body.upper()
    groups = []
    seen_numbered = set()
    unique_groups = []
    for intro in _AREA_INTRO.finditer(text):
        if (intro["section"] or intro["hazard"]) and not re.search(
            r"\b(?:HAZARD(?:OUS)? AREAS?|AREAS? DANGEROUS TO NAVIGATION)\b", text
        ):
            continue
        if re.search(
            r"\b(?:ALONG (?:A |THE )?LINE|JOINING LINES?|BETWEEN POSITIONS|"
            r"COAST(?:AL)?\s*LINE|RIG\s*LIST)\b", text
        ):
            return []
        group = []
        end = intro.end()
        while vertex := _AREA_VERTEX.match(text, end):
            lat, lon = vertex.groups()
            if _validate_coord_token(lat, "lat") or _validate_coord_token(lon, "lon"):
                return []
            y, x = coord_to_decimal(lat), coord_to_decimal(lon)
            if y is None or x is None:
                return []
            group.append((y, x))
            end = vertex.end()
        if (len(set(group)) < 3 or (intro["count"] and len(group) != int(intro["count"]))
                or (intro["survey"] and group[0] != group[-1])):
            return []
        if re.match(
            r"[\s.,;:]*(?:THEN\b|(?:[A-Z]|\d+)[.:]\s*\d|[0-9]{2}[-°])", text[end:]
        ):
            return []
        longitudes = [x for _, x in group]
        if not Polygon(group).is_valid or max(longitudes) - min(longitudes) > 180:
            return []
        groups.append(group)
        if intro["defined_area"]:
            key = (intro["defined_area"], tuple(group))
            if key in seen_numbered:
                continue
            seen_numbered.add(key)
        unique_groups.append(group)
    if groups and [p for group in groups for p in group] == parse_coordinates(body):
        return unique_groups
    return []


def _bare_danger_rings(body: str) -> List[Tuple[str, List[Tuple[float, float]]]]:
    intro = re.search(r"\b(?:DANGER|HAZARD)\s+AREA(S?)\b", body, re.I)
    if not intro and re.search(r"\b(?:EXERCISE|EXCERSISE) AREA\b", body, re.I):
        intro = re.search(r"\bFOLLOWING AREA(S)\b", body, re.I)
    if not intro:
        return []
    # A name must be on its own line, not the rest of the announcement.
    lines = [line.strip() for line in body[intro.end():].splitlines()[1:] if line.strip()]
    rings = []
    i = 0
    while i < len(lines):
        if not COORD_PATTERN.fullmatch(lines[i]):
            i += 1
            continue
        start = i
        while i < len(lines) and COORD_PATTERN.fullmatch(lines[i]):
            i += 1
        if start == 0:
            return []
        name = lines[start - 1].rstrip(":").strip()
        if not name or COORD_PATTERN.search(name) or re.match(r"THEN\b", name, re.I):
            return []
        coords, issues, _, _ = parse_coordinates_with_metadata("\n".join(lines[start:i]))
        if issues or len(set(coords)) < 3:
            return []
        rings.append((name, coords))
    plural = bool(intro[1])
    if (plural and len(rings) < 2) or (not plural and len(rings) != 1):
        return []
    if [p for _, ring in rings for p in ring] != parse_coordinates(body):
        return []
    return rings


def _lettered_area_sections(body: str) -> List[str]:
    """Match standalone area labels after 'IN AREAS', not lettered vertex labels."""
    intro = re.search(r"\bIN\s+AREAS[ \t]*:?\s*\n(?=[ \t]*A\.[ \t]*\r?$)", body, re.I | re.M)
    if not intro:
        return []
    sections = re.split(r"^[ \t]*[A-Z]\.[ \t]*\r?$", body[intro.end():], flags=re.I | re.M)[1:]
    if len(sections) < 2 or not all(len(_extract_coordinate_pair_tokens(s)) >= 2 for s in sections):
        return []
    return sections


_NAMED_HAZARD_HEADER = re.compile(r"^[ \t]*HAZARD AREA \d+[ \t]+\([^) \n][^)\n]*\):", re.I | re.M)
_SECTOR = re.compile(
    r"TRUE\s+BEARING:?\s*(\d{1,3})\s*°?\s*[-–]\s*(\d{1,3})\s*(?:°|DEGREES)?\.?\s*"
    r"SECTOR\s+LENGTH:?\s*(\d+(?:[.,]\d+)?)\s+(?:NAUTICAL\s+MILES?|NM)\b", re.I
)


def _arc_ring(center: Tuple[float, float], radius_nm: float, start: float = 0, sweep: float = 360) -> List[Tuple[float, float]]:
    """Sample a spherical circle or clockwise sector in latitude/longitude order."""
    lat, lon = map(math.radians, center)
    distance = radius_nm * 1852 / 6371008.8
    steps = math.ceil(sweep / 5)
    ring = [] if sweep == 360 else [center]
    for i in range(steps if sweep == 360 else steps + 1):
        bearing = math.radians(start + sweep * i / steps)
        y = math.asin(math.sin(lat) * math.cos(distance)
                      + math.cos(lat) * math.sin(distance) * math.cos(bearing))
        x = lon + math.atan2(math.sin(bearing) * math.sin(distance) * math.cos(lat),
                             math.cos(distance) - math.sin(lat) * math.sin(y))
        ring.append((math.degrees(y), (math.degrees(x) + 180) % 360 - 180))
    return _ensure_closed_ring(ring)


def _sector_ring(center: Tuple[float, float], sector: re.Match) -> List[Tuple[float, float]]:
    start, end = int(sector[1]), int(sector[2])
    sweep = (end - start) % 360
    radius = float(sector[3].replace(",", "."))
    if max(start, end) > 360 or not sweep or not radius:
        return []
    return _arc_ring(center, radius, start, sweep)


def _named_hazard_groups(body: str) -> List[List[Tuple[float, float]]]:
    sections = _NAMED_HAZARD_HEADER.split(body)[1:]
    if len(sections) < 2:
        return []
    groups = []
    for section in sections:
        coords = parse_coordinates(section)
        if re.match(r"\s*AN\s+AREA\s+WITHIN\s+THE\s+FOLLOWING\s+COORDINATES:", section, re.I):
            groups.append(coords)
            continue
        sector = _SECTOR.search(section)
        if not (len(coords) == 1 and sector and re.match(r"\s*A\s+SECTOR\s+WITH\s+ORIGIN\b", section, re.I)):
            return []
        ring = _sector_ring(coords[0], sector)
        if not ring:
            return []
        groups.append(ring)
    return groups


_NUMBERED_SHAPE_HEADER = re.compile(
    r"^[^\S\n]*(?:(?:HAZARD|DANGER)[ \t]+)?AREA[ \t]+(\d+)"
    r"(?=[:.]|[ \t]+[^\n]*STAGE\b|[ \t]+(?:INNER|OUTER)\s+AREA\b|[ \t]*$)",
    re.I | re.M,
)


def _numbered_shapes(body: str) -> List[List[Tuple[float, float]]]:
    if not re.search(r"\b(?:(?:HAZARD|DANGER)\s+AREAS?|RANGE\s+CLEARANCE\s+AREA)\b", body, re.I):
        return []
    sections = _NUMBERED_SHAPE_HEADER.split(body)
    if len(sections) < 5:
        return []
    rings = {}
    source = []
    for number, section in zip(sections[1::2], sections[2::2]):
        points, issues, _, _ = parse_coordinates_with_metadata(section)
        source.extend(points)
        if issues or not points:
            return []
        if len(points) == 1 and re.search(r"\bA SECTOR WITH (?:ORIGIN|ORIGO|ORIGON)\b", section, re.I):
            sector = _SECTOR.search(section)
            if not sector:
                sector = re.search(r"\bHEADING\s+(\d{1,3})-(\d{1,3})\s+DEGREES\.\s*"
                                   r"SECTOR LENGTH:?\s*(\d+(?:[.,]\d+)?)\s*NM\b", section, re.I)
            ring = _sector_ring(points[0], sector) if sector else []
        elif len(points) == 1 and re.search(r"\b(?:A\s+)?CIRCLE WITH\b", section, re.I):
            radius = re.search(r"\bRADIUS:?(?:\s+OF)?\s*(\d+(?:[.,]\d+)?)\s*NM\b", section, re.I)
            distance = float(radius[1].replace(",", ".")) if radius else 0
            ring = _arc_ring(points[0], distance) if distance else []
        elif re.search(r"(?im)^\s*(?:A|1)[.:]\s*\d", section) and len(set(points)) >= 3 and Polygon(points).is_valid:
            ring = _ensure_closed_ring(points)
        else:
            return []
        if not ring or (number in rings and rings[number] != ring):
            return []
        rings[number] = ring
    return list(rings.values()) if len(rings) >= 2 and source == parse_coordinates(body) else []


def _avoidance_buffers(body: str) -> List[List[Tuple[float, float]]]:
    intro = re.search(r"\bAVOID\b[^.!?\n]*?\bWITHIN\s+(\d+(?:[.,]\d+)?)\s*M(?:ET(?:RE|ER)S?)?"
                      r"\s+OF\s+THE\s+FOLLOWING\s*:", body, re.I)
    if not intro:
        return []
    distance = float(intro[1].replace(",", "."))
    sites = []
    for line in body[intro.end():].strip().splitlines():
        if not line.strip():
            continue
        label, sep, pos = line.partition(":")
        if not sep or not label.strip() or not COORD_PATTERN.fullmatch(pos.strip()):
            return []
        points = parse_coordinates(pos)
        if len(points) != 1:
            return []
        sites.extend(points)
    if distance <= 0 or len(sites) < 2 or sites != parse_coordinates(body):
        return []
    return [_arc_ring(site, distance / 1852) for site in sites]


def _radius_area_groups(body: str) -> List[List[Tuple[float, float]]]:
    normalized = _normalize_coordinate_pairs(body).replace("\u00a0", " ")
    intros = list(re.finditer(
        r"\b(?:AREAS?\s+(?:ARE\s+)?WITHIN|AREA\s+WITH)\s+"
        r"(?:A\s+)?RADIUS\s+OF\s+(\d+(?:[.,]\d+)?)\s*"
        r"(?:NM|NAUTICAL\s+MILES?)\s+FROM\s+"
        r"(?:THE\s+)?(?:FOLLOWING\s+)?POSITIONS?\s*:",
        normalized, re.I,
    ))
    if not intros:
        return []
    centers, issues, _, _ = parse_coordinates_with_metadata(body)
    distances = {float(intro[1].replace(",", ".")) for intro in intros}
    if issues or not centers or len(distances) != 1:
        return []
    distance = distances.pop()
    vertex = re.compile(
        rf"^[ \t]*[A-Z]\.[ \t]*({_LAT_PART}[NS])[ \t]+({_LON_PART}[EW])",
        re.I,
    )
    labelled_centers = []
    for i, intro in enumerate(intros):
        end = intros[i + 1].start() if i + 1 < len(intros) else len(normalized)
        started = False
        for line in normalized[intro.end():end].splitlines():
            if not line.strip() or (not started and re.fullmatch(r"\s*WGS\s*84\s+DATUM\s*", line, re.I)):
                continue
            match = vertex.match(line)
            if not match:
                break
            started = True
            labelled_centers.extend(parse_coordinates(f"{match[1]} {match[2]}"))
    if distance <= 0 or labelled_centers != centers:
        return []
    return [_arc_ring(center, distance) for center in dict.fromkeys(centers)]


def _labelled_perimeters(body: str) -> List[List[Tuple[float, float]]]:
    if not re.search(r"\bAREA DANGEROUS TO NAVIGATION\b", body, re.I):
        return []
    rings = []
    source = []
    for intro in re.finditer(r"\bBOUNDED BY:\s*(?=A\.)", body, re.I):
        # A longitude suffix may abut the next vertex label, e.g. "022-52EE.".
        end = intro.end()
        group = []
        for label in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            vertex = re.match(rf"\s*{label}\.\s*({_LAT_PART}[NS])\s+({_LON_PART}[EW])",
                              body[end:], re.I)
            if not vertex:
                break
            points = parse_coordinates(vertex[1] + " " + vertex[2])
            if len(points) != 1:
                return []
            group.extend(points)
            end += vertex.end()
        if len(group) < 3 or not Polygon(group).is_valid:
            return []
        source.extend(group)
        if group not in rings:
            rings.append(group)
    return rings if source == parse_coordinates(body) else []


def _coastal_sections(body: str) -> List[Tuple[List[Tuple[float, float]], str]]:
    if not re.search(r"\bTHEN\s+COASTAL LINE TO\b", body, re.I):
        return []
    intro = re.search(r"\bIN AREA BOUNDED BY:\s*(?=[AА]\.)", body, re.I)
    if not intro:
        return []
    sections = re.split(r"(?im)^[^\S\n]*([A-ZА])\.\s*(?=\d{2}-)", body[intro.end():])
    groups = []
    source = []
    for label, section in zip(sections[1::2], sections[2::2]):
        points, issues, _, _ = parse_coordinates_with_metadata(section)
        if issues or len(set(points)) < 2 or not re.search(r"THEN\s+COASTAL LINE TO", section, re.I):
            return []
        source.extend(points)
        label = label.upper().replace("А", "A")
        if len(set(points)) == 2:
            points = list(dict.fromkeys(points))
            note = f"Area {label}: two endpoints only; missing shoreline prevents polygon construction"
        elif Polygon(points).is_valid:
            note = f"Area {label}: coastal edges approximated by straight segments between published endpoints"
        else:
            return []
        groups.append((points, note))
    return groups if len(groups) > 1 and source == parse_coordinates(body) else []


def _structured_groups(body: str) -> List[List[Tuple[float, float]]]:
    return (_anchored_ship_groups(body) or _dated_range_areas(body)
            or _stated_perimeter(body)
            or _avoidance_buffers(body) or _radius_area_groups(body)
            or _numbered_shapes(body) or _labelled_perimeters(body)
            or _published_area_groups(body)
            or [points for points, _ in _coastal_sections(body)])


def _published_area_groups(body: str) -> List[List[Tuple[float, float]]]:
    """Group complete labelled boundary lists in explicitly described areas."""
    body = _normalize_coordinate_pairs(body).replace("\u00a0", " ")
    body = re.sub(r"(?<=[EW])(?=[A-Z]\.[ \t]*\d)", "\n", body, flags=re.I)
    body = re.sub(r"(?<=:)[ \t]*(?=A\.[ \t]*\d)", "\n", body, flags=re.I)
    if not re.search(
        r"\b(?:DANGER|HAZARD|IMPACT)\s+AREAS?\b|"
        r"\bFOLLOWING\s+(?:TWO\s+|THREE\s+)?AREAS?\s*:|"
        r"\bIN\s+AREAS?\s+BOUNDED\s+BY\s*:|"
        r"\bAREAS?\s+B[O0]UND(?:ED|EED|ET)?(?:\s+(?:BY|OF))?\b|"
        r"\bAREAS?\s+BORDERED\s+BY\b|"
        r"\bAREA\s+GIVEN\s+BY\s+THE\s+WAYPOINTS\s+BELOW\s*:|"
        r"\bAREAS?\s+DANGEROUS\s+TO\s+NAVIGATION\b|"
        r"\bNOTIFICATION\s+AREA\s+\d+\s*:|"
        r"\bFOLLOWING\s+HAZARDOUS\s+ROCKET\s+DEBRIS\s+AREA\s+HAS\s+BEEN\s+DECLARED\s*:|"
        r"\bDANGEROUS\s+AREAS\s+TO\s+NAVIGATION\b[\s\S]*?"
        r"\bBOUNDED\s+BY\s*:[ \t]*\r?\n[ \t]*AREA[ \t]*:[ \t]*[A-Z][ \t]*(?:\r?\n|$)",
        body, re.I,
    ):
        return []
    if re.search(r"\b(?:SHIPS ANCHORED|ALONG (?:A |THE )?LINE|COASTAL LINE|RIG\s*LIST)\b", body, re.I):
        return []
    points, issues, corrections, _ = parse_coordinates_with_metadata(body)
    if issues:
        return []
    for correction in corrections:
        body = re.sub(
            rf"(?<![\w,-])(?<!\d\.){re.escape(correction['before'])}(?![\w.,-])",
            correction["after"], body, flags=re.I,
        )
    vertex = re.compile(
        rf"^[ \t]*([A-Z]|\d{{1,2}})\.[ \t]*({_LAT_PART}[NS])[ \t]+"
        rf"({_LON_PART}[EW])[ \t]*[.,;]?[ \t]*$", re.I,
    )
    groups = []
    current = []
    previous_label = None
    before_first_vertex = []
    for line in body.splitlines():
        match = vertex.match(line)
        if match:
            label = match[1].upper()
            if current and label in {"A", "1"} and previous_label != label:
                groups.append(current)
                current = []
            point = parse_coordinates(match[2] + " " + match[3])
            if len(point) != 1:
                return []
            current.extend(point)
            previous_label = label
        elif line.strip():
            if not groups and not current:
                before_first_vertex.append(line)
            if re.match(r"^[ \t]*(?:[A-Z]|\d{1,2})\.[ \t]*\d{2}[-–°]", line, re.I):
                return []
            if current:
                groups.append(current)
                current = []
            previous_label = None
    if current:
        groups.append(current)
    if not groups:
        return []
    source = [point for group in groups for point in group]
    if any(len(set(group)) < 3 for group in groups):
        return []
    if source != points:
        prefix = "\n".join(before_first_vertex)
        if (len(points) != len(source) + 1 or points[1:] != source
                or not re.search(r"\bROCKET\s+FIR(?:E?ING|ING)\s+FROM\b", prefix, re.I)
                or parse_coordinates(prefix) != points[:1]):
            return []
        groups.insert(0, points[:1])
    for width in range(1, len(groups) // 2 + 1):
        if len(groups) % width == 0 and groups == groups[:width] * (len(groups) // width):
            groups = groups[:width]
            break
    return groups


def _api_multipoint_matches_published_area(body: str, geometry: dict) -> bool:
    """Recognize API point sets corresponding to a single published area."""
    if geometry.get("type") != "MultiPoint":
        return False
    groups = _published_area_groups(body)
    if len(groups) != 1:
        return False
    points = groups[0]
    if points[0] == points[-1]:
        points = points[:-1]
    if len(points) < 3 or not Polygon(points).is_valid:
        return False
    remaining = list(geometry.get("coordinates", []))
    if len(remaining) != len(points):
        return False
    for lat, lon in points:
        expected = (lon, lat)
        matches = []
        for i, point in enumerate(remaining):
            if len(point) != 2:
                continue
            if all(
                abs(actual - value) < 0.000001
                or abs(actual - math.trunc(value * 600 + math.copysign(1e-8, value)) / 600) < 0.000001
                for actual, value in zip(point, expected)
            ):
                matches.append(i)
        if len(matches) != 1:
            return False
        remaining.pop(matches[0])
    return True


def _anchored_ship_groups(body: str) -> List[List[Tuple[float, float]]]:
    sections = re.split(r"\bSHIPS ANCHORED ON THE FOLLOWING POSITIONS:", body, flags=re.I)
    if len(sections) != 2 or not re.search(r"\bDANGER AREA\b", sections[0], re.I):
        return []
    boundary, issues, _, _ = parse_coordinates_with_metadata(sections[0])
    sites = parse_coordinates(sections[1])
    if issues or not sites or len(boundary) < 4 or boundary[0] != boundary[-1]:
        return []
    return [boundary, *([site] for site in sites)]


def _stated_perimeter(body: str) -> List[List[Tuple[float, float]]]:
    intro = re.search(
        r"\b(?:STAY OUTSIDE\s+T?THE FOLLOWING COORDINATES\b|"
        r"THE FOLLOWING COORDINATES SHOWS? THE DANGER AREA\b|"
        r"FOLLOWING HAZARD AREA\s*:|"
        r"STAY OUTSIDE\s+THE FOLLOWING DANGER AREA\b"
        r"(?:\s+DURING\s+THE\s+ANNOUNCED\s+TIME\s+PERIODS?)?\s*:)",
        body, re.I,
    )
    if not intro:
        return []
    section = body[intro.end():].split("<", 1)[0]
    points, issues, _, _ = parse_coordinates_with_metadata(section)
    labels = re.findall(r"\b([A-Z])\.\s*(?=\d)", section, re.I)
    if issues and len(points) >= 2 and points == parse_coordinates(body):
        return [points]
    if (len(set(points)) < 3 or labels != list("ABCDEFGHIJKLMNOPQRSTUVWXYZ"[:len(points)])
            or points != parse_coordinates(body) or not Polygon(points).is_valid):
        return []
    return [points]


def _dated_range_areas(body: str) -> List[List[Tuple[float, float]]]:
    if "IN AREA BETWEEN" not in body.upper():
        return []
    sections = list(re.finditer(
        r"(?im)^[ \t]*[A-Z]\.[ \t]+\d{1,2} [A-Z]{3} IN AREA BETWEEN\s+"
        rf"({_LAT_PART}[NS])\s+({_LAT_PART}[NS])\s+AND\s+({_LON_PART}[EW])\s+({_LON_PART}[EW])"
        r"\.?[ \t]*\r?$", body))
    if len(sections) < 2 or len(sections) != body.upper().count("IN AREA BETWEEN"):
        return []
    if len(COORD_TOKEN_PATTERN.findall(body)) != 4 * len(sections):
        return []
    rings = []
    for section in sections:
        tokens = section.groups()
        if any(_validate_coord_token(t, axis) for t, axis in zip(tokens, ("lat", "lat", "lon", "lon"))):
            return []
        y1, y2, x1, x2 = map(coord_to_decimal, tokens)
        if y1 is None or y2 is None or x1 is None or x2 is None or y1 == y2 or not 0 < abs(x2 - x1) < 180:
            return []
        rings.append([(y1, x1), (y1, x2), (y2, x2), (y2, x1)])
    return rings


def _inferred_rectangle_groups(body: str) -> List[List[Tuple[float, float]]]:
    intro = re.search(r"\bIN\s+AREAS\s+DANGEROUS\s+TO\s+NAVIGATION[^\S\n]*\n", body, re.I)
    if not intro:
        return []
    lines = body[intro.end():].splitlines()
    if len(lines) < 8:
        return []
    for label, line in zip("ABCDEFGH", lines[:8]):
        fields = line.strip().split(maxsplit=1)
        if len(fields) != 2 or fields[0].upper() != label or not COORD_PATTERN.fullmatch(fields[1]):
            return []
    if any(re.match(r"^\s*[A-Z][ .:]\s*\d", line, re.I) for line in lines[8:]):
        return []
    coords, issues, corrections, count = parse_coordinates_with_metadata(body)
    if count != 8 or issues or corrections or Polygon(coords).is_valid:
        return []
    if max(x for _, x in coords) - min(x for _, x in coords) >= 180:
        return []
    groups = [coords[:4], coords[4:]]
    rectangles = [Polygon(group) for group in groups]
    if not all(p.is_valid and p.area > 0 and p.equals(p.envelope) for p in rectangles):
        return []
    return groups if rectangles[0].disjoint(rectangles[1]) else []


def parse_coordinate_groups(body: str) -> List[List[Tuple[float, float]]]:
    """Split coordinates into enumerated groups (A., B., 1., 2., etc.)."""
    if _RIG_LIST_HEADING.search(body):
        return []
    body = _normalize_coordinate_pairs(body)
    structured = _structured_groups(body)
    if structured:
        return structured
    rings = _bare_danger_rings(body)
    if rings:
        return [coords for _, coords in rings]
    named = _named_hazard_groups(body)
    if named:
        return named
    sections = _lettered_area_sections(body)
    if len(sections) > 1:
        return [parse_coordinates(section) for section in sections]
    explicit = _explicit_area_groups(body)
    if explicit:
        return explicit
    inferred = _inferred_rectangle_groups(body)
    if inferred:
        return inferred
    # Normalize Cyrillic direction letters to Latin before matching
    translit_map = str.maketrans({"С": "N", "Ю": "S", "В": "E", "З": "W"})
    norm_body = body.translate(translit_map)
    upper_body = norm_body.upper()
    # Normalize input: ensure potential group start markers (A., Б., 1., etc)
    # are on their own lines, especially if preceded by punctuation.
    # Accept both Latin and Cyrillic single-letter enumerators
    normalized_body = re.sub(
        r"([:,.\.;])\s*((?:[A-Z\u0410-\u042F]|\d{1,2})\.)", r"\1\n\2", norm_body
    )
    normalized_body = re.sub(
        r"\s+((?:[A-Z\u0410-\u042F])\.)\s*(?=\d{2,3}-)",
        r"\n\1 ",
        normalized_body,
    )

    lines = normalized_body.splitlines()
    groups: List[List[Tuple[float, float]]] = []
    current: List[Tuple[float, float]] = []
    # Accept Latin (A-Z), Cyrillic (А-Я), or 1-2 digit numbers as group markers
    enum_pattern = re.compile(r"^\s*(([A-Z\u0410-\u042F])|(\d{1,2}))\.")
    # Numbered area headers (e.g. "AREA 1", "AREA 2") define top-level group boundaries.
    # Within such a block, single-letter labels (A., B., C., D.) are polygon vertices,
    # not group separators.
    area_header_pattern = re.compile(r"^\s*AREA\s+\d+\s*$", re.IGNORECASE)
    lettered_sections = re.split(r"(?m)^\s*[A-Z\u0410-\u042F]\.", normalized_body)[1:]
    has_lettered_areas = (
        sum(len(COORD_PATTERN.findall(section)) >= 3 for section in lettered_sections)
        >= 2
    )
    single_area_polygon = (
        any(
            keyword in upper_body
            for keyword in (
                "AREA TEMPORARILY DANGEROUS",
                "IN AREA TEMPORARILY DANGEROUS",
                "THE AREA TEMPORARILY DANGEROUS",
                "AREA BOUNDED BY",
                "IN AREA BOUNDED BY",
            )
        )
        and not any(
            keyword in upper_body
            for keyword in (
                "AREAS TEMPORARILY DANGEROUS",
                "AREAS BOUND BY",
                "IN AREAS BOUND BY",
                "РАЙОНАХ",
            )
        )
        and not has_lettered_areas
    )
    in_named_area = False
    for raw in lines:
        line = raw.strip()
        if area_header_pattern.match(line):
            # Start a new group for each named area block
            if current:
                groups.append(current)
                current = []
            in_named_area = True
            continue
        if enum_pattern.match(line):
            marker_match = enum_pattern.match(line)
            # Search from an offset rather than a slice so COORD_PATTERN's token-start
            # lookbehind still sees the marker (e.g. the "47." of a mistyped 47.35-5N).
            rest_start = marker_match.end() if marker_match else 0
            rest = line[rest_start:].strip()
            is_alpha_marker = bool(marker_match and marker_match.group(2))
            if in_named_area or (single_area_polygon and is_alpha_marker):
                # Inside a named AREA block: vertex labels accumulate into the current group
                if rest:
                    for lat, lon in COORD_PATTERN.findall(line, rest_start):
                        lat_dec = coord_to_decimal(lat)
                        lon_dec = coord_to_decimal(lon)
                        if lat_dec is not None and lon_dec is not None:
                            current.append((lat_dec, lon_dec))
            else:
                # Normal behaviour: each label starts a new group
                if current:
                    groups.append(current)
                    current = []
                if rest:
                    for lat, lon in COORD_PATTERN.findall(line, rest_start):
                        lat_dec = coord_to_decimal(lat)
                        lon_dec = coord_to_decimal(lon)
                        if lat_dec is not None and lon_dec is not None:
                            current.append((lat_dec, lon_dec))
            continue
        for lat, lon in COORD_PATTERN.findall(line):
            lat_dec = coord_to_decimal(lat)
            lon_dec = coord_to_decimal(lon)
            if lat_dec is not None and lon_dec is not None:
                current.append((lat_dec, lon_dec))
    if current:
        groups.append(current)
    return groups


def parse_cancellations(body: str) -> List[str]:
    """Extract cancellation references.

    We purposely broaden parsing to capture simple NAVAREA style references like
    'CANCEL 47/18', multi-word forms like 'CANCEL THIS MESSAGE 01 JAN 19' and the
    existing message ID formats (HYDROARC, NAVAREA, NAV WARN, etc.) and DTG
    formats. Returned values are the captured target strings without the
    leading 'CANCEL '.
    """
    cancels: List[str] = []
    # Primary regex (already excludes the leading 'CANCEL ' via group)
    cancels.extend(CANCEL_PATTERN.findall(body))
    continuation_pattern = re.compile(
        r"\s*\d+/\d+(?:\s*[,;]\s*(?:AND\s+)?\d+/\d+)*" r"\s*[,;.]?\s*",
        re.IGNORECASE,
    )
    in_cancel_block = False
    for line in body.splitlines():
        has_cancel = bool(re.search(r"\bCANCEL\b", line, re.IGNORECASE))
        if not has_cancel and not (
            in_cancel_block and continuation_pattern.fullmatch(line)
        ):
            in_cancel_block = False
            continue
        in_cancel_block = not line.rstrip().endswith((".", "="))
        for m_dtg_var in RE_CANCEL_THIS_VARIANT_DTG.finditer(line):
            normalized = f"THIS MSG {m_dtg_var.group(1).strip().upper()}"
            if normalized not in cancels:
                cancels.append(normalized)
        for m_dtg in RE_CANCEL_BARE_DTG.finditer(line):
            token = m_dtg.group(1).strip().upper()
            if token not in cancels:
                cancels.append(token)
        for m in re.findall(r"\b(\d+/\d+)\b", line):
            # Skip if a longer token already captured (e.g., structured id)
            if any(c.endswith(m) for c in cancels):
                continue
            if m not in cancels:
                cancels.append(m)
    # Heuristic: resolve 'CANCEL NAVAREA NN' (bare number, no area/year) by correlating
    # with a full NNN/YY reference found elsewhere in the body.
    for line in body.splitlines():
        if "CANCEL" not in line.upper():
            continue
        for bare_m in re.finditer(r"\bNAVAREA\s+(\d+)\b(?!/)", line, re.IGNORECASE):
            bare_num = bare_m.group(1)
            for full_m in re.finditer(r"\b" + re.escape(bare_num) + r"/(\d+)\b", body):
                full_ref = bare_num + "/" + full_m.group(1)
                if not any(c.endswith(full_ref) for c in cancels):
                    cancels.append(full_ref)
    # Heuristic: drop any plain number/year token that corresponds to the message's own id
    msg_id_match = MSG_ID_PATTERN.search(body)
    if msg_id_match:
        own_suffix_m = re.search(r"(\d+/\d+)", msg_id_match.group(1))
        if own_suffix_m:
            own_suffix = own_suffix_m.group(1)
            cancels = [c for c in cancels if c != own_suffix]
    return cancels


from typing import Optional


_DISTRESS = re.compile(
    r"\b(?:DISTRESS\s+(?:SIGNAL|ALERT|BEACON)\s+RECEIVED|DISABLED\s+AND\s+ADRIFT|"
    r"(?:MAN|PERSONS?)\s+OVERBOARD|PERSONS?\s+(?:REPORTED\s+)?MISSING|"
    r"REQUESTING\s+ASSISTANCE|IN\s+NEED\s+OF\s+ASSISTANCE|RED\s+FLARE\s+SIGHTED|"
    r"CAPSIZED\s+AND\s+ADRIFT|SEARCH\s+AND\s+RESCUE\s+(?:OPERATION|MISSION)S?)\b", re.I
)
_DRILL = re.compile(r"\b(?:EXERCISES?|DRILLS?)\b(?!\s+(?:(?:EXTREME\s+)?CAUTION|RIG)\b)", re.I)
_MARINE_WORK = re.compile(
    r"\b(?:(?:SEISMIC|GEOPHYSICAL|GEOPHISICAL|GEOTECHNICAL|HYDROGRAPHIC|UNDERWATER)\s+SURVE(?:Y|RY)S?|"
    r"(?:SURVEY|HYDROGRAPHIC|GEOTECHNICAL|UNDERWATER|DIVING|DREDGING)\s+(?:OPERATIONS?|WORKS?)|"
    r"DREDGING\s+(?:IN|VESSELS?|MAINTENANCE)|GEOPHYSICAL\s+WORKS|"
    r"(?:ВОДОЛАЗНЫЕ|ДНОУГЛУБИТЕЛЬНЫЕ|ГИДРОТЕХНИЧЕСКИЕ|ГЕОФИЗИЧЕСКИЕ|СЕЙСМОРАЗВЕДОЧНЫЕ)\s+РАБОТЫ)\b", re.I
)
_CABLE_WORK = re.compile(
    r"\b(?:(?:CABLE|PIPELINE)[\s-]+(?:LAYING|REPAIR|SURVEY|INSTALLATION|OPERATIONS?)|"
    r"(?:REPAIR|INSTALLATION|LAYING)\s+OF\s+(?:(?:A|THE|SUBSEA|SUBMARINE)\s+)*(?:CABLE|PIPELINE))\b", re.I
)


def _activity_hazard(text: str) -> Optional[str]:
    text = " ".join(text.upper().split())
    if _DISTRESS.search(text) or (
        re.search(r"\b(?:UNREPORTED|OVERDUE|DISABLED AND ANCHORED)\b", text)
        and re.search(r"\b(?:ASSIST IF POSSIBLE|KEEP A SHARP LOOKOUT|PERSONS? ON BOARD)\b", text)
    ) or (
        "ADRIFT" in text and "ASSIST IF POSSIBLE" in text and "ON BOARD" in text
    ):
        if not _DRILL.search(text):
            return "distress report"
    if _MARINE_WORK.search(text) and not _CABLE_WORK.search(text):
        return "marine operations"
    return None


_TOPIC_PHRASES = [
    (re.compile(pattern, re.I), hazard)
    for pattern, hazard in (
        (r"\b(?:(?:NAVAL|NAVY|MILITARY|NATO|TORPEDO|BOMBING|JAMMING|SHIP'S|SHIPS')"
         r"\s+EXERCISES?|SHIPS\s+EXERCISES)\b", "military exercise"),
        (r"\bAIDS?\s+RESTORED\b", "aid restored"),
        (r"\b(?:GPS|GNSS)\s+(?:SIGNAL\s+)?INTERFERENCE\b", "positioning interference"),
        (r"\bICEBREAKING\s+ASSISTANCE\s+(?:IS\s+)?(?:TEMPORARILY\s+)?SUSPENDED\b", "icebreaking suspended"),
        (r"\bSPACE\s+WEATHER\b", "space weather"),
        (r"\b(?:ЗАПРЕТН(?:ЫЕ|ЫЙ)\s+ПЛАВАНИЯ\s+ВСЕХ\s+СУДОВ|"
         r"ПЛАВАНИЕ\s+ЗАПРЕЩЕНО)\b", "navigation restriction"),
    )
]


def _phrase_hazard(body: str) -> Optional[str]:
    return next((hazard for pattern, hazard in _TOPIC_PHRASES if pattern.search(body)), None)


def classify_hazard(body: str) -> Optional[str]:
    """Very simple keyword-based hazard classifier with Russian PRIPs keywords."""
    if not body:
        return "general"

    if _RIG_LIST_HEADING.search(body):
        return "rig list"

    text = body.upper()
    if activity := _activity_hazard(text):
        return activity
    if re.search(r"\bVESSEL\s+ON\s+FIRE\b", text):
        return "vessel fire"

    # Derelict vessel
    # EN: DERELICT, ADRIFT, VESSEL, M/V
    # RU: БРОШЕННОЕ/БЕЗ ЭКИПАЖА/ДРЕЙФУЕТ, СУДНО, КОРАБЛЬ
    if ("DERELICT" in text or "БРОШЕНН" in text or "БЕЗ ЭКИПАЖА" in text) and (
        "ADRIFT" in text
        or "ДРЕЙФ" in text
        or "M/V" in text
        or "VESSEL" in text
        or "СУДНО" in text
        or "КОРАБЛ" in text
    ):
        return "derelict vessel"

    # Shoals
    # EN: SHOAL, SHALLOW, BANK
    # RU: МЕЛИ, ОТМЕЛЬ, МАЛЫЕ ГЛУБИНЫ, БАНКА
    if (
        "SHOAL" in text
        or "SHALLOW" in text
        or "BANK" in text
        or "МЕЛЬ" in text
        or "МЕЛИ" in text
        or "ОТМЕЛ" in text
        or "МАЛЫЕ ГЛУБИНЫ" in text
        or "БАНКА" in text
        or "БАНКИ" in text
    ):
        return "shoals"

    # Aid to navigation outage
    # EN: RACON, LIGHT, BUOY, BEACON + INOPERATIVE/UNLIT/DAMAGED/EXTINGUISHED
    # RU: РАКОН, МАЯК, БУЙ, ОГНИ, НЕ РАБОТАЕТ, ПОГАШЕН, НЕ ГОРИТ, ПОВРЕЖДЕН
    if (
        "RACON" in text
        or "РАКОН" in text
        or "LIGHT" in text
        or "ОГН" in text
        or "МАЯК" in text
        or "БУЙ" in text
        or "BEACON" in text
        or "ПРИЧАЛЬНЫЙ ОГОНЬ" in text
    ) and (
        "INOPERATIVE" in text
        or re.search(r"\bIS\s+(?:MISSING|UNRELIABLE)\b", text)
        or "UNLIT" in text
        or "DAMAGED" in text
        or "EXTINGUISHED" in text
        or "NOT OPERATIVE" in text
        or "НЕ РАБОТАЕТ" in text
        or re.search(r"\bНЕ\s+ДЕЙСТВУ(?:ЕТ|ЮТ)\b", text)
        or "НЕИСПРАВЕН" in text
        or "НЕ ИСПРАВЕН" in text
        or "НЕ ГОРИТ" in text
        or "ПОГАШЕН" in text
        or "ПОВРЕЖД" in text
        or "СНЕСЕН" in text
        or "СНЕСЁН" in text
        or "СНЕСЕНА" in text
    ):
        return "aid to navigation outage"

    # Hazardous operations
    # EN: ROCKET, MISSILE, FIRING, GUNNERY, HAZARDOUS OPERATIONS, LIVE FIRE
    # RU: РАКЕТНЫЕ, ПУСК, СТРЕЛЬБЫ, АРТИЛЛЕРИЙСКИЕ, ОПАСНЫЕ РАЙОНЫ/РАБОТЫ
    if (
        "ROCKET" in text
        or "MISSILE" in text
        or "FIRING" in text
        or "GUNNERY" in text
        or "LIVE FIRE" in text
        or "HAZARDOUS OPERATIONS" in text
        or "HAZ OPS" in text
        or "РАКЕТ" in text
        or "ПУСК" in text
        or "СТРЕЛЬБ" in text
        or "АРТИЛЛЕРИЙСКИЕ" in text
        or "АРТИЛЛЕРИЙСКАЯ" in text
        or "БОЕВЫЕ СТРЕЛЬБЫ" in text
        or "ОПАСНЫЕ РАБОТЫ" in text
        or "ОПАСНЫЙ РАЙОН" in text
        or "ОПАСНЫЕ РАЙОНЫ" in text
        or "МИНОПОДРЫВ" in text
        or "МИНОВЗРЫВ" in text
        or "МИНОРАБОТЫ" in text
    ):
        return "hazardous operations"

    # Scientific mooring
    # EN: MOORING, OCEANOGRAPHIC, SCIENTIFIC BUOY
    # RU: ЯКОРНОЕ ОГРАЖДЕНИЕ, БУЙ С КАБЕЛЕМ, НАУЧНАЯ СТОЯНКА/БУЙ, ОКЕАНОГРАФИЧЕСКИЙ БУЙ
    if (
        "MOORING" in text
        or "SCIENTIFIC MOORING" in text
        or "OCEANOGRAPHIC" in text
        or "SCIENTIFIC BUOY" in text
        or "ЯКОРН" in text
        or "БУЙ С КАБЕЛ" in text
        or "НАУЧН" in text
        or "ОКЕАНОГРАФИЧЕСК" in text
    ):
        return "scientific mooring"

    # Chart advisory
    # EN: ENC CANCELLED/UPDATED
    # RU: ЭЛЕКТРОННАЯ КАРТА ОТМЕНЕНА/ОБНОВЛЕНА
    if (
        "ENC" in text or "ЭНК" in text or "ЭЛЕКТРОННАЯ НАВИГАЦИОННАЯ КАРТА" in text
    ) and (
        "CANCELLED" in text
        or "CANCELED" in text
        or "WITHDRAWN" in text
        or "SUSPENDED" in text
        or "ОТМЕНЕНА" in text
        or "ОТМЕНЁНА" in text
        or "ОТМЕНЕН" in text
        or "СНЯТА" in text
        or "СНЯТ" in text
        or "АННУЛИРОВАНА" in text
        or "ОБНОВЛЕНА" in text
        or "ОБНОВЛЁНA" in text
    ):
        return "chart advisory"

    # Ice / Icebergs
    # EN: ICE, SEA ICE, ICEBERG(S), BERGS, PACK ICE, DRIFT ICE
    # RU: ЛЕД, ЛЬДЫ, ДРЕЙФУЮЩИЙ ЛЕД, ПАЧКА ЛЬДА/СПЛОЧЕННЫЙ ЛЕД, АЙСБЕРГ(И)
    if (
        "ICEBERG" in text
        or "ICEBERGS" in text
        or "BERGS" in text
        or "SEA ICE" in text
        or "PACK ICE" in text
        or "DRIFT ICE" in text
        or "ICE EDGE" in text
        or "POLYNYA" in text
        or "ЛЁД" in text
        or "ЛЕД" in text
        or "ЛЬДЫ" in text
        or "ДРЕЙФУЮЩИЙ ЛЁД" in text
        or "ДРЕЙФУЮЩИЙ ЛЕД" in text
        or "ДРЕЙФ ЛЬДА" in text
        or "СПЛОЧЕННЫЙ ЛЁД" in text
        or "СПЛОЧЕННЫЙ ЛЕД" in text
        or "ПРИПАЙ" in text
        or "КРОВАТЬ ЛЬДА" in text  # less common phrase, included for robustness
        or "АЙСБЕРГ" in text
        or "АЙСБЕРГИ" in text
        or "КРОМКА ЛЬДА" in text
        or "ПОЛЫНЬЯ" in text
    ):
        return "ice and icebergs"

    # Underwater cables / pipelines
    # EN: CABLE, PIPELINE, SUBSEA, UMBILICAL, TELECOM CABLE
    # RU: КАБЕЛЬ, ТРУБОПРОВОД, КАБЕЛЬНАЯ
    if (
        "CABLE" in text
        or "PIPELINE" in text
        or "SUBSEA" in text
        or "UMBILICAL" in text
        or "TELECOM" in text
        or "КАБЕЛ" in text
        or "ТРУБОПРОВОД" in text
    ):
        return "cable"

    return _phrase_hazard(body) or "general"


_HAZARD_TO_CATEGORY: dict = {
    "rig list": ("Rig list", "Rig list"),
    "military exercise": ("military", "Military Exercise"),
    "distress report": ("Distress/SAR", "Distress Report"),
    "vessel fire": ("accident", "Vessel on Fire"),
    "aid restored": ("navigation", "Navigation Aid Restored"),
    "positioning interference": ("navigation", "Positioning Interference"),
    "icebreaking suspended": ("navigation", "Icebreaking Assistance Suspended"),
    "marine operations": ("Marine Operations", "Marine Operations"),
    "space weather": ("navigation", "Space Weather"),
    "navigation restriction": ("navigation", "Navigation Restriction"),
    "firing_exercises": ("military", "Firing Exercises"),
    "hazardous operations": ("military", "Hazardous Operations"),
    "derelict vessel": ("accident", "Derelict Vessel"),
    "cable": ("cable", "Underwater Cable"),
    "shoals": ("navigation", "Shoals"),
    "aid to navigation outage": ("navigation", "Aid to Navigation Outage"),
    "chart advisory": ("navigation", "Chart Advisory"),
    "ice and icebergs": ("navigation", "Ice and Icebergs"),
    "scientific mooring": ("other", "Scientific Mooring"),
    "general": ("other", "General Warning"),
}


def classify_category(hazard_type: Optional[str]) -> tuple:
    """Map a hazard type to its display category and title."""
    return _HAZARD_TO_CATEGORY.get(
        hazard_type or "general", ("other", "General Warning")
    )


def refresh_topic_labels(props: dict) -> None:
    """Apply new phrase rules to stored warnings without discarding specific labels."""
    body = props.get("body") or ""
    if not body and not props.get("hazard_type"):
        return
    if _RIG_LIST_HEADING.search(body):
        hazard = "rig list"
    elif props.get("hazard_type") == "firing_exercises" or str(props.get("msg_id", "")).startswith("ANDOYA_"):
        hazard = "firing_exercises"
    elif activity := _activity_hazard(body):
        hazard = activity
    elif props.get("category") in (None, "other") and props.get("hazard_type") in (None, "general"):
        hazard = classify_hazard(body)
        if hazard == "general" and props.get("category"):
            return
    else:
        return
    if hazard:
        category, title = classify_category(hazard)
        props.update(hazard_type=hazard, category=category, title=title)


def _coastal_area_edge(body: str, coords: List[Tuple[float, float]]) -> Optional[Tuple[str, str]]:
    intro = re.search(
        r"\bDANGER\s+AREA\s+IS\s+ESTABLISHED\s+WITH\s*IN[.:]\s*(?:PROCEED\s+WITH\s+CAUTION\.\s*)?",
        body, re.I,
    )
    if not intro:
        return None
    vertices = []
    edge_index = None
    for line in body[intro.end():].splitlines():
        line = line.strip()
        if not line:
            continue
        if COORD_PATTERN.fullmatch(line):
            vertices.append(line)
        elif line.upper() == "THEN COASTAL LINE TO" and vertices and edge_index is None:
            edge_index = len(vertices)
        else:
            break
    if edge_index is None or edge_index >= len(vertices) or len(coords) < 3:
        return None
    points, issues, _, _ = parse_coordinates_with_metadata("\n".join(vertices))
    if issues or points != coords or not Polygon(points).is_valid:
        return None
    return vertices[edge_index - 1], vertices[edge_index]


def analyze_geometry(
    body: str, coords: List[Tuple[float, float]]
) -> Tuple[str, Optional[float]]:
    """Infer geometry kind and possible radius.

    Added heuristics:
      - multipoint: list-style enumerations (1. 2. 3.) with multiple coordinates and feature keywords.
      - polygon: explicit perimeter lists, boundary terms, or first ~= last closure.
      - linestring: 'ALONG LINE' or many points not otherwise polygon/multipoint.
      - circle: radius phrase.
      - empty: no coords -> still return 'point' but renderer will create null geometry.
    """
    if _RIG_LIST_HEADING.search(body):
        return ("multipoint" if len(coords) > 1 else "point"), None
    body = _normalize_coordinate_pairs(body)
    text = body.upper()
    if structured := _structured_groups(body):
        if len(structured) == 1 and _stated_perimeter(body) and parse_coordinates_with_metadata(body)[1]:
            return "linestring", None
        return ("polygon" if len(structured) == 1 else "geometrycollection"), None
    radius: Optional[float] = None
    circle_pattern = re.search(
        r"(WITHIN\s+)?(\d+(?:\.\d+)?)\s*(NM|NAUTICAL MILES?|MILES?|MILE)\s+RADIUS", text
    )
    if not circle_pattern and len(coords) == 1:
        circle_pattern = re.search(r"\b(RADIUS OF)\s+(\d+(?:\.\d+)?)\s*(?:NM|NAUTICAL MILES?)"
                                   r"\s+FROM THE FOLLOWING POSITION\b", text)
    if len(coords) == 2 and re.search(r"\b(?:MOVED|RELOCATED)\s+TO\s+POS(?:ITION)?\b", text):
        return "multipoint", None
    geometry: Optional[str] = None
    if circle_pattern and coords:
        try:
            radius = float(circle_pattern.group(2))
            geometry = "circle"
        except ValueError:
            pass
    if geometry != "circle":
        if _coastal_area_edge(body, coords):
            return "polygon", None
        if rings := _bare_danger_rings(body):
            return ("polygon" if len(rings) == 1 else "geometrycollection"), None
        if (len(_lettered_area_sections(body)) > 1 or _named_hazard_groups(body)
                or _inferred_rectangle_groups(body)):
            return "geometrycollection", None
        feature_terms = [
            "WELL",
            "BUOY",
            "BUOYS",
            "HEAD",
            "PLATFORM",
            "STATION",
            "LIGHT",
            "LIGHTS",
            "BEACON",
            "RIGLIST",
            "ЗНАК",
            "СВЕТЯЩИЙ",
            "СВЕТЯЩ",
            "БУЙ",
            "БУИ",
            "МАЯК",
            "СТВОР",
            "ЯКОРНЫЙ",
        ]
        feature_term_hits = sum(1 for term in feature_terms if term in text)
        has_numeric_enum = bool(re.search(r"(?m)^\s*\d+\.\s", text))
        has_alpha_enum = bool(
            re.search(
                r"(?m)(?:^\s*|[\s:;,])([A-Z\u0410-\u042F])\.\s*(?=\d{2,3}-)",
                text,
            )
        )
        has_enumeration = has_numeric_enum or has_alpha_enum
        line_keywords = [
            "ALONG LINE",
            "JOININGLINE",
            "JOINING LINES",
            "BETWEEN POSITIONS",
            "ПО ЛИНИИ",
            "ОСЕВАЯ ЛИНИЯ",
            "ПО ОСИ ФАРВАТЕРА",
        ]
        has_explicit_line = any(keyword in text for keyword in line_keywords)
        if not has_explicit_line and len(coords) >= 3 and _explicit_area_groups(body):
            geometry = "polygon"

        # Polygon by keywords
        # English: "AREA BOUNDED", "AREA BOUNDED BY"
        # Russian: "РАЙОНЕ" (area/zone), often with "ЗАПРЕТНОМ"
        # (prohibited), "ДЛЯ ПЛАВАНИЯ" (for navigation)
        if not geometry and len(coords) >= 3:
            polygon_keywords = [
                "AREA BOUNDED BY",
                "AREA BOUNDED",
                "AREAS BOUND BY",
                "BOUNDED BY",
                "BOUND BY",
                "IN THE AREA OF",
                "IN AREA OF",
                "TEMPORARILY DANGEROUS",  # Baltic NAVTEX
                "TEMPORARILY RESTRICTED",
                "РАЙОНЕ",  # Russian: area/zone
                "РАЙОНАХ",
            ]
            if any(keyword in text for keyword in polygon_keywords):
                geometry = "polygon"

        # Closed ring
        if not geometry and len(coords) >= 4:
            f_lat, f_lon = coords[0]
            l_lat, l_lon = coords[-1]
            if abs(f_lat - l_lat) < 1e-4 and abs(f_lon - l_lon) < 1e-4:
                geometry = "polygon"

        # Explicit line cues should win over generic count-based heuristics.
        if not geometry and len(coords) >= 2 and has_explicit_line:
            geometry = "linestring"

        # Multipoint: enumerated aids/marks with one coordinate per item.
        if (
            not geometry
            and len(coords) >= 2
            and has_enumeration
            and feature_term_hits > 0
            and not has_explicit_line
        ):
            geometry = "multipoint"

        # Multipoint: non-enumerated dense list of named aids/objects with coordinates.
        # This captures PRIP texts where each line names a separate mark/light but
        # numbering (1., 2., ...) is omitted.
        if not geometry and len(coords) >= 5 and feature_term_hits >= 2:
            if not has_explicit_line:
                geometry = "multipoint"

        # Linestring for many points (cable, track)
        if not geometry and (
            has_explicit_line or (len(coords) >= 5 and len(coords) != 4)
        ):
            geometry = "linestring"
        # Fallback resolution
        if not geometry and len(coords) > 1:
            if len(coords) == 4 and ("AREA" in text and "BOUND" in text):
                geometry = "polygon"
            else:
                geometry = "linestring" if len(coords) > 2 else "point"
    if not geometry:
        geometry = "point" if coords else "point"
    return geometry, radius


def extract_year(msg_id: Optional[str], dtg: Optional[datetime]) -> Optional[int]:
    """Infer four-digit year from msg_id suffix (e.g., 136/25 -> 2025) or dtg.

    Rules:
      - If msg_id ends with /YY where YY are digits, map 00-79 -> 2000-2079, 80-99 -> 1980-1999 (assumption).
      - Else fall back to dtg.year if available.
    """
    if msg_id:
        m = re.search(r"/(\d{2})(?:\b|\D*$)", msg_id)
        if m:
            yy = int(m.group(1))
            if 0 <= yy <= 79:
                return 2000 + yy
            else:
                return 1900 + yy
    if dtg:
        return dtg.year
    return None


def parse_prip_block(text: str, region: str) -> Dict[str, Dict]:
    """
    Extract all COASTAL WARNING blocks for a region (MURMANSK or WEST).
    Return dict keyed by numeric id as string (e.g., '285' or '177') with fields:
      {
        'id': '285',
        'region': 'MURMANSK',
        'year_suffix': '25' or None,
        'raw': 'full block text',
        'title': 'first line of the block',
        'areas': 'first 1-2 lines after header, if present',
        'has_cancel_line': True/False
      }
    """
    results: Dict[str, Dict] = {}
    for m in RE_PRIP_BLOCK.finditer(text):
        block_full = m.group(1)
        block_region = m.group(2).upper()
        if block_region != region.upper():
            continue

        wid = m.group(3)  # numeric id
        year_suffix = m.group(4)  # may be None

        # Clean trailing 'NNNN'
        block_clean = re.sub(r"\nNNNN\s*$", "", block_full.strip(), flags=re.IGNORECASE)

        # Try to get a short 'areas' context line or two
        lines = [ln.strip() for ln in block_clean.splitlines() if ln.strip()]
        title = lines[0] if lines else ""
        areas = ""
        if len(lines) >= 2:
            # Often second line is area (e.g., 'BARENTS SEA', 'KARA SEA ...')
            areas = lines[1]
            if (
                len(lines) >= 3
                and len(lines[2]) < 140
                and not lines[2].startswith("ZCZC")
            ):
                # optionally add one more hint line
                areas += " | " + lines[2]

        has_cancel_line = bool(RE_CANCEL_LINE.search(block_clean))

        results[wid] = {
            "id": wid,
            "region": block_region,
            "year_suffix": year_suffix,
            "raw": block_clean,
            "title": title,
            "areas": areas,
            "has_cancel_line": has_cancel_line,
        }
    return results


def parse_prip_header(headertext: str) -> Tuple:
    # this is a sample header:
    #  ПРИП АРХАНГЕЛЬСК 62/25 ПРИП АРХАНГЕЛЬСК 62 КАРТА 19030
    #  ПРИП МУРМАНСК 291/25 ПРИП МУРМАНСК 291 КАРТА 13004 МОТОВСКИЙ ЗАЛИВ ГУБА ЭЙНА

    if match := PRIP_HEADER.match(headertext):
        area = match.group(1)
        msg_id = match.group(2)
        year = match.group(3)
        maps = (match.group(4) or "").split()
        details = match.group(5)
    else:
        return None, None, None, None, None

    return (area, msg_id, year, maps, details)


def prip_parse_cancellations(body: str, year: Optional[str] = None) -> List[str]:
    """Extract cancellation references from PRIP text.

    Handles:
      - Cross-reference cancellations: plain NNN/YY tokens (e.g. ОТМ 282/25).
      - Self-cancellation dates in Russian: ОТМ ЭТОТ НР DDHHMM MONTH[=]
        or ОТМ ЭТОТ НР DD MONTH [YEAR][=].
    Self-cancellation dates are normalized to English 'THIS MSG DDHHMM UTC MON YY'
    format so the frontend can parse them uniformly.
    """
    cancels: List[str] = []
    # Cross-reference cancellations (NNN/YY)
    cancels.extend(PRIP_CANCEL_PATTERN.findall(body))
    for line in body.splitlines():
        if "ОТМ" in line.upper():
            for m in re.findall(r"\b(\d+/\d+)\b", line):
                if any(c.endswith(m) for c in cancels):
                    continue
                if m not in cancels:
                    cancels.append(m)

    # Russian self-cancellation dates (ОТМ ЭТОТ НР ...)
    for m in RE_PRIP_SELF_CANCEL.finditer(body):
        digits, ru_month_raw, yr_raw = m.group(1), m.group(2), m.group(3)
        en_month = _ru_month_to_en(ru_month_raw)
        if not en_month:
            continue
        # Normalize to DDHHMM
        if len(digits) == 6:  # DDHHMM
            ddhhmm = digits
        elif len(digits) == 2:  # DD only → assume 00:00
            ddhhmm = digits + "0000"
        else:
            continue
        # Resolve year (2-digit)
        if yr_raw:
            yr_2 = yr_raw[-2:]  # handle 2028 → 28
        elif year:
            yr_2 = str(year)[-2:]
        else:
            continue
        normalized = f"THIS MSG {ddhhmm} UTC {en_month} {yr_2}"
        if normalized not in cancels:
            cancels.append(normalized)

    return cancels


# --- Top-level parser ---
def parse_navwarns(text: str) -> List[NavwarnMessage]:
    """Parse full NAVWARN bulletin text into messages.

    Only DTG tokens that appear on their own line start a new message; this
    prevents splitting on embedded cancellation references like 'CANCEL THIS MSG 222359Z AUG 25.'
    """
    lines = text.strip().splitlines()
    current_dtg: Optional[str] = None
    current_body_lines: List[str] = []
    messages: List[NavwarnMessage] = []

    def flush():
        if current_dtg is not None:
            body = "\n".join(current_body_lines).strip()
            msg = NavwarnMessage.from_text(current_dtg, body)
            messages.append(msg)

    for raw_line in lines:
        line = raw_line.rstrip()
        if DTG_LINE_PATTERN.match(line):
            # Start of a new message
            if current_dtg is not None:
                flush()
                current_body_lines = []  # type: ignore
            current_dtg = line.strip()
        else:
            current_body_lines.append(line)
    # Flush last
    flush()

    # Fallback: If no DTG-triggered messages were found but text is non-empty,
    # treat the entire blob as a single message (NAVAREA style without explicit DTG line)
    if not messages and text.strip():
        body = "\n".join(
            lines
        ).strip()  # include full text so msg id regex can hit first line
        # Try to extract an embedded DTG from the body text rather than
        # blindly using the first line (which is usually a message header).
        dtg_match = DTG_PATTERN.search(body)
        dtg_str = dtg_match.group(1) if dtg_match else ""
        msg = NavwarnMessage.from_text(dtg_str, body)
        messages.append(msg)

    # If multiple messages, normalize msg_id by stripping trailing parentheses group
    if len(messages) > 1:
        for m in messages:
            if m.msg_id:
                m.msg_id = re.sub(r"\([^)]*\)$", "", m.msg_id)
    return messages


def parse_prips(raw_prips: List[Tuple[str, str]]) -> List[NavwarnMessage]:
    """Parse list of PRIPs into messages."""
    messages: List[NavwarnMessage] = []

    def flush():
        for raw_header, raw_prip in raw_prips:
            msg = NavwarnMessage.prip_from_text(raw_header, raw_prip)
            messages.append(msg)

    flush()

    return messages


# --- Example usage ---
if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Parse NAVWARN messages from a file or stdin and output structured data."
    )
    parser.add_argument(
        "file",
        nargs="?",
        help="Input file path (if omitted, read from stdin)",
    )
    parser.add_argument(
        "-j", "--json", action="store_true", help="Output messages as JSON list"
    )
    args = parser.parse_args()

    if args.file:
        try:
            with open(args.file, "r", encoding="utf-8") as f:
                text = f.read()
        except OSError as e:
            print(f"Error reading {args.file}: {e}", file=sys.stderr)
            sys.exit(1)
    else:
        if sys.stdin.isatty():
            # No file and stdin is a TTY: prompt user
            print("Reading NAVWARN text from stdin (Ctrl-D to end)...", file=sys.stderr)
        text = sys.stdin.read()

    messages = parse_navwarns(text)

    if args.json:
        serializable = [
            {
                "dtg": m.dtg.isoformat() if m.dtg else None,
                "raw_dtg": m.raw_dtg,
                "msg_id": m.msg_id,
                "year": m.year,
                "coordinates": m.coordinates,
                "cancellations": m.cancellations,
                "hazard_type": m.hazard_type,
                "body": m.body,
            }
            for m in messages
        ]
        json.dump(serializable, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    else:
        for m in messages:
            dtg_disp = m.dtg.isoformat() if m.dtg else m.raw_dtg
            print(
                f"{dtg_disp} | {m.msg_id or 'NO-ID'} | {m.hazard_type} | {len(m.coordinates)} coords | {len(m.cancellations)} cancellations"
            )
