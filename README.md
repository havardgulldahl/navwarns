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

Individual warning JSON files remain indented for readability. Published live
and annual GeoJSON collections are minified and omit warning properties whose
values are `null` or `[]`. Features without a location retain `geometry: null`.

## Sharing the map

Bookmark the address bar or use **Share** to copy a link. **Copy view link**
pins the UTC date, map position, filters, overlays and selected warning.
**Copy date link** opens that day with default settings. **Copy live link**
always opens the latest feed. A warning's **Copy link** includes its date
and ID, so it opens directly without depending on the sender's filters.

- [July 17, 2025](https://havardgulldahl.github.io/navwarns/?date=2025-07-17)
- [A mapped warning](https://havardgulldahl.github.io/navwarns/?date=2025-07-17&warning=NAVAREA+XIX+63%2F25)
- [A general warning](https://havardgulldahl.github.io/navwarns/?date=2025-07-17&warning=HYDROARC+103%2F25)

Combine `date=YYYY-MM-DD`, `warning=ID`, `map=latitude,longitude,zoom`,
`active=1`, `category=military,navigation` and `layers=eez,navarea` as query
parameters. Category and layer lists specify what is **visible**; omit them
for defaults or leave them empty to deselect all. Layer names are `bathymetry`,
`labels`, `grid`, `eez`, `territorial`, `baselines`, `shelf` and `navarea`.
Links query the available archive, not a frozen snapshot.

## Warning dates

Drag the timeline or select a year to jump to January 1. Use the date field
or the previous/next day buttons for exact UTC dates. **Today** returns to
the live feed. Historical views combine the selected year's archive with
live warnings and earlier warnings with a known expiry in or after that
year. The archive builder writes these earlier warnings to `docs/carryover.json`.

The timeline shows warnings in force (`valid_from` / `valid_until`). The start
can be a fallback such as first observation, not necessarily the issue date.
Optional `active_from` and `active_until` describe the activity itself, as
inclusive UTC dates (`YYYY-MM-DD`). The map counts the whole day; check the
original message for hours. A warning can be upcoming or its activity can
have ended while the warning is still in force.

Area colours indicate category. Active areas have a thick solid outline
and stronger fill; upcoming areas are dashed, ended activities dotted,
and unknown activity has a thin solid outline. **Active today** refers to
the UTC day, not the current moment. Popups can show explicit daily UTC
hours separately; expand **Original message** for the full schedule.

When a single interval cannot be established (including separate periods),
both activity dates are omitted. **Unknown** warnings remain visible unless
**Active only** is selected. Cancellation alone never establishes activity.

The popup distinguishes issue times from local observations. **Expiry: Not
specified** means there is no known end, not that a warning is permanent.
Recent in-force rosters and bulletins provide a dated confirmation for some
open-ended warnings. The live collection stores these UTC dates once per
warning ID in `confirmed_on`, shared by all its geometries. The map hides
confirmations later than the selected day. Archives omit this live index.

## Polar basemap

The map projects locally bundled [Natural Earth 1:10m land and bathymetry](https://www.naturalearthdata.com/downloads/10m-physical-vectors/)
into EPSG:3575. Darker blues indicate deeper water, with bands starting at
200, 1,000, 2,000, 3,000 and 4,000 metres. These generalized depths and coastlines
are not for navigation. The Layers menu shows the depth key and toggles
bathymetry, geographic labels and the latitude/longitude grid independently.
To run locally, use `python3 -m http.server 8000 --bind 127.0.0.1 --directory docs`
and open [the map](http://127.0.0.1:8000/).
To rebuild the bundled geometry after installing dependencies, run `python3 scripts/build_natural_earth.py`.

### Maritime boundaries

The Layers menu shows exclusive economic zone (EEZ) boundaries by default.
Territorial sea outlines (zoom 5+), national baselines, extended continental
shelves and NAVAREA warning regions can be toggled separately. Hover over
a line for its type, source and, where available, document date.

- Solid slate lines indicate treaties or court rulings; long dashes mark 200 NM
  limits. Amber dashes indicate unsettled boundaries. Other dashed slate lines
  include median lines, joint regimes and unilateral claims.
- Purple lines concern the seabed, not sovereignty over the water. Treaties are
  solid; submissions, recommendations, deposits and other claims are dashed.
- Teal NAVAREA lines indicate warning coordination, not national jurisdiction.

The overlays are generalized snapshots north of 40°N, not historical reconstructions
or navigational products. They do not change with the warning timeline.
Run `python3 scripts/convert_boundaries.py` to rebuild [the local GeoJSON](docs/maritime_boundaries.geojson)
using the bundled Natural Earth land mask and the following sources:

- Flanders Marine Institute (VLIZ), [Marine Regions](https://www.marineregions.org/):
  [EEZ v12](https://doi.org/10.14284/632), [Territorial Seas v4](https://doi.org/10.14284/633)
  (2023) and [Extended Continental Shelves v2](https://doi.org/10.14284/697)
  (2024), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Lines are
  filtered, clipped and simplified; territorial outlines include landward edges.
- United States Coast Guard, [Global Navigation Warning Areas](https://www.arcgis.com/home/item.html?id=161e115920164289af6d70130b3e8a1f).
  Arctic sector edges are extended from the display cutoff at 89°N to the pole,
  and land crossings and artificial date-line seams are removed.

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

