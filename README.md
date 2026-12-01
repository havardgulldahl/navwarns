# navwarns

Scraping, parsing, interpreting and mapping NAVWARN (navigational warning) bulletins for the Arctic.

Current data sources:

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
Andøya danger-area features are also left intact: their polygons come from
OLEX route vertices, not from coordinates in the warning text.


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
