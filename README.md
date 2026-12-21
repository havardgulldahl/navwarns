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

1. Every night, download all active warnings and split into separate NavWarns using simple heuristics.
[![Fetch NAVWARNs](https://github.com/havardgulldahl/navwarns/actions/workflows/scrape.yml/badge.svg)](https://github.com/havardgulldahl/navwarns/actions/workflows/scrape.yml)

2. Assign categories and titles using deterministic word filters. Use geometry
   supplied by the issuing authority when available; otherwise parse the
   coordinates in the warning text. Warnings without a location stay unmapped.

3. Collect all current Navwarns into a single map to show on https://havardgulldahl.github.io/navwarns

## Polar basemap

The map projects locally bundled [Natural Earth 1:10m land and bathymetry](https://www.naturalearthdata.com/downloads/10m-physical-vectors/)
into EPSG:3575. Darker blues indicate deeper water, with bands starting at
200, 1,000, 2,000, 3,000 and 4,000 metres. These generalized depths and coastlines
are not for navigation. The Layers menu shows the depth key and toggles
bathymetry, geographic labels and the latitude/longitude grid independently.
To run locally, use `python3 -m http.server 8000 --bind 127.0.0.1 --directory docs`
and open [the map](http://127.0.0.1:8000/).
To rebuild the bundled geometry after installing dependencies, run `python3 scripts/build_natural_earth.py`.

## Nightly scrape schedule

| Time (UTC) | Sources |
| --- | --- |
| 01:00 | HYDROARC, Rosatom (NAVAREA XX), PRIP |
| 04:00 | Kystverket (NAVAREA XIX and NAVCO), NAVTEX Sweden, NAVAREA I, Andøya |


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

