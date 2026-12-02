# navwarns

Scraping, parsing, interpreting and mapping NAVWARN (navigational warning) bulletins for the Arctic.

Current data sources:

* [UK Hydrographic Office NAVAREA I warnings](https://msi.admiralty.co.uk/RadioNavigationalWarnings#navarea1) (excludes UK Coastal/WZ warnings)
* Navigational warnings for the Barents, White and Kara seas by Rosatom
* Coastal warnings for Murmansk, Arkhangelsk 
* HYDROARC warnings by Norway and Canada 

The three `www.mapm.ru` PRIP feeds use the Russian Trusted Root CA rather
than a root in Requests' default bundle. Only those URLs use the
[bundled CA certificate](scripts/mapm-root-ca.pem), obtained from the
[issuer's distribution site](https://gu-st.ru/content/lending/russian_trusted_root_ca_pem.crt).
Certificate and hostname verification remain enabled.

## Overview

1. Every night, download all active HYDROARC warnings and split into separate NavWarns using simple heuristics.
[![Fetch NAVWARNs](https://github.com/havardgulldahl/navwarns/actions/workflows/scrape.yml/badge.svg)](https://github.com/havardgulldahl/navwarns/actions/workflows/scrape.yml)

2. Run an LLM on the text to classify, clarify and extract location details
[![.github/workflows/parse.yml](https://github.com/havardgulldahl/navwarns/actions/workflows/parse.yml/badge.svg)](https://github.com/havardgulldahl/navwarns/actions/workflows/parse.yml)

3. Collect all current Navwarns into a single map to show on https://havardgulldahl.github.io/navwarns

Warnings without a specific mapped location, including whole-NAVAREA XIX notices,
are listed in the lower-right **General warnings** panel instead of drawn on the
map. Expand a warning to read its details or download its GeoJSON. The panel
follows the same date and category filters as the map. It hides at country-level
zoom (level 5 and closer) and reappears when you zoom back out.

In map popups and the General warnings panel, warnings containing Cyrillic text
have a **Translate to English** link. It opens the warning in Google Translate
in a new tab, leaving the original visible.

Recognized in-force lists and cancellation-only bulletins are kept in the source
history but omitted from current and archived map GeoJSON. Before omitting them,
the Python archive builder checks their explicit references against inferred warning
dates and logs conflicts and missing records. An omission from a list does not change
a warning's expiry.

Run `python -m scripts.scraper_navareai` to refresh NAVAREA I. The scraper
archives the daily Admiralty table under `history/<year>/NAVAREAI/` and moves
withdrawn features to history. Only NAVAREA I references listed as warnings,
not references mentioned inside their text, count as sightings.

The daily pull and regeneration use the same live-map builder. It deduplicates
by warning ID and body and excludes warnings whose expiry has passed. Without
an expiry, a warning stays on the live map if its start is less than 90 days
old, is unknown, or the issuing source has confirmed that warning in the last
90 days. Both stale-file cleanup and map publication use the same per-source
confirmation lists under `current/.in_force_*`. These record individual IDs
from active feeds (NGA, Admiralty, Swedish NAVTEX), explicitly active
Kystverket records, and the dated PRIP in-force rosters. Both checks also accept
explicit active references in recognized, recently issued status bulletins,
not every warning mentioned in text or still present on a website. A failed fetch does
not refresh confirmation. Confirmations never override a known expiry or
prevent a scraper from archiving a withdrawn warning. To rebuild the live map, run
`python -m scripts.regenerate --live-map-only`.

Scraping and regeneration write individual warning files as UTF-8 JSON with
two-space indentation and a trailing newline. Older files adopt this format
when rewritten; raw snapshots and aggregate maps have their own formats.

The GeoJSON property `cancelled_by` identifies what ended the warning: `"self"`
for an explicit self-expiry, or the ID of the bulletin that cancelled it. An
earlier external cancellation takes precedence over a later scheduled expiry.
`null` means no cancelling bulletin is known, even if `valid_until` is set
(for example from an activity window or last sighting). Popups show the
attribution only when known. The former `summary` property is no longer emitted.

Kystverket NAVAREA XIX and NAVCO responses are kept as raw JSON snapshots in
`history/<year>/NAVAREAXIX/` and `history/<year>/NAVCO/`. A changed response on
the same day is saved separately; existing snapshots are not overwritten.
Generated features use the API's WKT geometry when available. Archive builds
use each endpoint's snapshots to infer first and last sightings independently;
the last-seen date is an estimate, not an official cancellation time.
`python -m scripts.regenerate --dry-run` previews reparsing generated features;
regeneration leaves raw API snapshots untouched.
Regeneration replaces the complete set of features for each warning in its
own directory. When a boundary changes from many groups to fewer, it removes
obsolete members only after writing the replacements. A dry run lists those
removals without changing the files.
Andøya danger-area features are also left intact: their polygons come from
OLEX route vertices, not from coordinates in the warning text.

For text warnings such as NAVAREA XIX 100/23, the parser can infer an unmarked
area break after D. It requires `IN AREAS DANGEROUS TO NAVIGATION`, exactly
eight consecutive A-H vertices, an invalid combined ring, and two disjoint
axis-aligned rectangles traced in source order. Both output features carry
`geometry_inference: disjoint_rectangles_from_unmarked_vertex_list` so reviewers
can distinguish this split from one stated in the notice.

Parser GeoJSON features omit `properties.invalid_geometries` when no problem
was detected. Otherwise it is a list of strings identifying the affected area
and reason, including source boundaries or coordinates repaired or omitted
even when the exported geometry is valid. An issue with a combined boundary
is reported on both resulting features. This property is not a workbook column.
For notices listing bare danger- or hazard-area names immediately above their
respective coordinate lists, the names are read as headings, not matched
against a dictionary. They may include spaces, numbers, punctuation, and
non-English characters. Singular `DANGER AREA` or `HAZARD AREA` with one such
heading produces a single Polygon rather than a collection. The
parser closes each ring in source order without repairing intersections.
An affected polygon therefore retains both the crossing and its diagnostic.
NAVAREA XIX 21/23 uses hemisphere prefixes (`N72-04.1 E014-25.4`) rather
than suffixes. The parser accepts these pairs and closes the VORTEX OUTER
hazard-area boundary without altering the source text.
Spaced prefix pairs such as `N69 01,80 E015 29,70` are also accepted.
Mixed degree/minute separators, two-digit prefixed longitudes, and a longitude
immediately followed by the next vertex label are normalized for both coordinate
extraction and grouping. Explicit buoy relocations retain both positions.
Where a notice lists anchored ships after a closed danger boundary, the ship
positions remain points separate from the polygon. Repeated dated `IN AREA
BETWEEN` entries giving two latitudes and two longitudes each are separate
rectangles, not a track connecting dates.
Numbered vertices under `FOLLOWING DANGER AREA:` form one boundary, not
separate point features.
Numbered HOTEL and LIMA headings following a hazard-areas announcement each
start a separate polygon, even when two areas share a vertex.
Within a single hazard-area list, letter labels need not be unique: vertices
retain their source order. A longitude such as `015 43,0E` after a latitude
is read as 15 degrees and 43 minutes east.
For a single danger-area boundary such as NAVAREA XIX 128/26, `THEN COASTAL
LINE TO` between listed vertices denotes a coastline that was not supplied.
The parser draws a straight segment and records its endpoints in
`properties.geometry_approximation`; it does not reconstruct the shoreline.
In lettered coastal areas with multiple boundaries, `geometry_inference`
identifies each straight-edge approximation. An area with only two distinct
endpoints stays a line: the missing shoreline cannot be reconstructed by
closing it. The workbook row carries the combined inference notes.

An explicit avoidance distance in metres applying to a list of named sites
produces a separate circular buffer per site, not a corridor or a polygon
through the sites. Numbered notices may also mix sectors, circles and listed
perimeters; repeated identical numbered areas are exported once per notice.

An explicit `RIGLIST`, `RIG LIST`, or `RIG-LIST` bulletin exports the reported
positions as one Point or MultiPoint. Coverage limits and trailing notes do
not supply rig positions or buffer radii. Entries with unusable positions are
flagged rather than connected to a neighbouring entry.

When a workbook warning has no directly parsed geometry, two explicit degree
ranges can define a rectangle: `73 N to 78 N and 018 E to 025 E`, or
`68° and 70,5° north, and 013° and 019° east`. Distinct rectangles stay
separate even if they overlap. One-sided, degenerate, pole-touching or
ambiguous antimeridian bounds are not converted.

## Nightly scrape schedule

| Time (UTC) | Sources |
| --- | --- |
| 01:00 | HYDROARC, Rosatom (NAVAREA XX), PRIP |
| 04:00 | Kystverket (NAVAREA XIX and NAVCO), NAVTEX Sweden, NAVAREA I, Andøya |

Use **Actions → Fetch NAVWARNs → Run workflow** to run both batches. Scheduled
and manual batches share a writer queue: each starts from the latest default
branch, attributes cancellations, cleans stale warnings, rebuilds the live map
and current-year archive, then commits the results together. A failed source
does not stop other scrapers. Each batch copies only its sources' recorded
timestamps; a missing timestamp leaves the published value unchanged.

## Run it yourself

1. Create / activate a virtual environment (optional but recommended)
2. Install dependencies:

```bash
pip install -r requirements.txt
```

3. Run the text parser against a file containing one or more NAVWARN messages:

```bash
python scripts/scraper.py sample.txt
```

Or pipe data via stdin:

```bash
cat sample.txt | python scripts/scraper.py
```

4. For JSON output add `--json`:

```bash
python scripts/scraper.py sample.txt --json
```

Example line-oriented (non‑JSON) output:

```
2025-08-19T23:59:00 | HYDROARC 136/25(15) | derelict vessel | 1 coords | 2 cancellations
```

The parser:

* Recognises DTG lines in the form `DDHHMMZ MON YY` only when they appear alone on a line.
* Avoids splitting on embedded cancellation references (e.g. `CANCEL THIS MSG 222359Z AUG 25`).
* Normalises message IDs (removes a trailing parenthesised suffix) when multiple messages are present in a single batch, to match current test expectations.
* Performs simple hazard classification via keyword heuristics – refine as needed.

## License

See `LICENSE`.
