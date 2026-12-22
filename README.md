# Green public finance, crowding in, and local growth — EIB data retrieval methodology

This repository documents the methodology for retrieving a project-level dataset of
European Investment Bank (EIB) financed operations from public sources. The records
are collected from the EIB projects portal, enriched with detail from each
operation's project page and documents, and matched to the EIB's official climate
classification; sub-national location is attached where the source text allows.
Developed for the LSE Green public finance workstream (PI: Prof. Neil Lee).

## Scope

The dataset covers EIB finance contracts signed in the European Union, 1959–2026.
Project-level fields are consistently populated from the early 2000s onward;
climate classification is available from 2016 and at project level from 2018.
The unit of analysis is the financed operation; amounts are signed (not disbursed)
and expressed in euro.

## Data model

The dataset is assembled in three layers. The raw signature × country grain of the
spine is preserved throughout; project- and country-level tables are derived views.

| Layer | Source | Grain | Principal fields |
|---|---|---|---|
| Spine | Financed-operations export (`data/raw/loanExport.xlsx`) | signature × country | name, country, sector, signature date, signed amount (EUR), description |
| Enrichment | Project pages and documents (portal) | operation | project number and URL, promoter, status, proposed EIB finance, total cost, signature record, document (ESDS/NTS) text |
| Derived | Classifiers and geocoding | operation | climate tag and share, sector and technology tags, direct/intermediated flag, apportioned country shares, NUTS code and coordinates |

The annual Climate Action and Sustainability (CAS) detailed lists are retained as a
validation benchmark for the climate classifier rather than as the classification
label itself. The EIB began publishing climate action (mitigation and adaptation)
figures in 2016, initially at country/aggregate level, with project-level detailed
lists from 2018; from 2021 the reporting was expanded to add environmental
sustainability alongside climate action (reported together as climate action and
environmental sustainability). This is an expansion of reporting scope, not a change
of definition. The lists provide country-level geography only. Provenance is
recorded in `docs/data_provenance.md`.

## Sources

- **Financed-operations list (identifiers and core fields), JSON:**
  `https://www.eib.org/provider-eib-plr/app/loans/list?…&pageNumber=N&itemPerPage=K`.
  Each record includes the project number, URL, title, truncated description,
  signature date (epoch milliseconds), amount, and country/region/sector tags.
- **Financed-operations export (spine), Excel:** the same dataset at signature ×
  country grain, retained at `data/raw/loanExport.xlsx`.
- **Project page (full text and document links):**
  `https://www.eib.org/en/projects/all/<id>`.
- **CAS register files:** `https://www.eib.org/attachments/registers/<docnum>.<xlsx|pdf>`
  (register filter `documentTypes=CLIMATEACTIONDATA`).

Access date: November 2026. The list and export are live and revised as new
contracts are signed; a collection run is pinned to its harvest date and treated as
a fixed snapshot for analysis.

## Retrieval methodology

| Stage | Module | Input → output |
|---|---|---|
| 1 Harvest | `harvest_ids.py` | list API → operation identifiers, URLs and core fields |
| 2 Apportion | `apportion.py` | spine → per-country shares, operation totals, grain flags |
| 3 Enrich (pages) | `fetch_pages.py` | project pages → promoter, status, finance, signature record |
| 4 Enrich (documents) | `fetch_pdfs.py` | ESDS/NTS PDFs → document text and location cues |
| 5 Climate benchmark | `cas_append.py`, `build_cas.py` | CAS lists → climate tag, share, completeness cross-check |
| 6 Quality assurance | `qa_checks.py` | panel + spine → reconciliation, fill rates, sanity checks |
| 7 Financing channel | `classify.py` | sector, title, description, promoter → direct/intermediated flag |
| 8a Locatability | `locatability.py`, `gazetteer.py` | place names and asset terms → locatability tier |
| 8b Geocode | `geocode.py` | named places → coordinates and NUTS 3 code, with precision |

Stages 1–6 constitute the collection stage. Classification and geocoding operate on
the collected panel and are run, and re-run, independently of collection.

## Financing channel and locatability

`run_classify.py` marks each operation as direct or intermediated and assigns a
locatability tier. Both are rule-based and deterministic; the rule applied and the
evidence for it are recorded for every operation, and weak or contradictory cases are
marked for manual review.

| Tier | Definition | Intended use |
|---|---|---|
| `site` | a single physical asset at a named place | coordinates |
| `named_asset` | an identifiable asset that is not one point: a line, or two or three counted sites, in named places | line or several coordinates |
| `town_region` | a named town, city, county or region without an identifiable asset, including networks and multi-scheme programmes confined to that area | NUTS 2–3 |
| `national` | no sub-national place identified; not evidence of country-wide coverage | country level only |

The tier is assigned independently of the financing channel. For an intermediated
operation it describes the area served by the intermediary, so only `town_region` and
`national` apply. The tiers extend those of the Ireland pilot; `named_asset` was added after the first
hand audit. Place names are matched offline against NUTS
2021 regions and the GeoNames populated-places extract, restricted to the countries
recorded for the operation. A tier records the precision that the published text is
expected to support; it is not a geocode. `investment_type` marks direct operations not
fixed to a place: research and development programmes (`rdi`) and vehicles, vessels and
aircraft (`vehicles`). A place recorded for these is that of the promoter or the service
area. Framework loans to public authorities are
marked as direct, since no financial intermediary is involved, and are identified in
`is_framework`. "Direct" and "national"
are the default outcomes and record an absence of evidence; operations without
descriptive text are marked for review.

Descriptions are taken from the portal's list record and, where published, the project
page. About 45% of project pages, mostly for operations before 2002, show no
description; the list record supplies one for 83% of these. The same text is published in
the `Description` column of the financed-operations export.

## Geocoding

`run_geocode.py` assigns coordinates and a NUTS 2021 level 3 code to each town named by an
operation, one row per operation and place. Lookup is offline, against GeoNames (places of
500 inhabitants or more) and a table of airports; only the NUTS boundaries are downloaded,
once, from Eurostat GISCO. `geo_precision` states what a coordinate refers to: `asset` (the
asset itself, airports only), `locality` (the centre of the named town, in or near which
the asset stands) or `unmatched`. Homonyms are resolved by the region or the other places
named in the text, and otherwise by population, in which case they are marked in
`geo_review`. Lines are represented by the places they connect. Regions named without a
town are not assigned coordinates.

## Apportionment

The export is published at signature × country grain: an operation signed across
several countries appears as one row per country, each recording that country's
signed amount. `apportion.py` derives, without collapsing the grain, the operation
total (`project_total_eur`), the per-country amount (`country_share_eur`) and share
(`country_share_pct`), and grain descriptors (`n_countries`, `is_multicountry`,
`is_eu_aggregate`). In the November 2026 export, 618 of 17,285 operations span more
than one country; the label "EU Countries" denotes a pan-EU allocation not
attributable to a single member state. Deduplication to the operation or project
level is performed downstream as a derived view, so that totals remain re-cuttable
and all source rows are retained for reconciliation.

## Quality assurance

Each country scrape is admitted to the panel only after passing automated checks in
`qa_checks.py`:

- **Reconciliation** of scraped row and project counts against the export baseline
  for the country; a shortfall indicates missing operations.
- **Field fill rates** for the enrichment fields; a sharp cross-country deviation
  indicates a parser fault rather than a data difference.
- **Sanity invariants** at row level (numeric amounts, signed not exceeding total
  cost, plausible signature years).
- **Climate completeness** (`cas_append.completeness_check`): every CAS-tagged
  operation for the country must be matched in the scrape.

The CAS files are pan-EU, so the climate completeness cross-check applies to every
country without modification.

## Repository layout

```
config/pilot.yaml          collection scope (country, years, sectors)
data/raw/                  financed-operations export and caches (git-ignored)
data/interim/              harvested identifiers, apportioned spine, parsed pages
data/processed/            tidy operation-level tables
src/eibscraper/            retrieval modules
scripts/                   orchestration (run_pilot.py) and build steps
docs/                      provenance and methodology notes
tests/                     parser and apportionment tests
```

## Execution

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# place the financed-operations export at data/raw/loanExport.xlsx
# set the collection scope in config/pilot.yaml

python scripts/build_spine.py          # stage 2: apportioned spine + views
python scripts/run_pilot.py            # stages 1,3,4 for the configured scope
python scripts/recover_missing.py      # operations in the export but not the harvest (+ config/manual_overrides.yaml)
python scripts/build_cas.py            # stage 5: folds in recovered operations; climate tag + completeness
python scripts/run_qa.py <panel.csv> <country>   # stage 6: QA gate
python scripts/run_classify.py         # stages 7, 8a: financing channel + locatability tier
python scripts/run_geocode.py          # stage 8b: coordinates + NUTS 3
```

Outputs are written to `data/processed/` (operation-level tables) and
`data/interim/` (identifiers, apportioned spine, HTML and PDF caches). Caches and
all data are git-ignored.

## Caveats

- Structured geography in the portal is country-level only; sub-national location is
  held in free-text descriptions and the ESDS/NTS documents and requires geocoding
  with manual validation. A place named in a description is not necessarily the
  investment site.
- Intermediated operations (sector "Credit lines"; approximately 28% of rows) have
  no public final beneficiary or site and cannot be geocoded to a site without EIB
  internal data; they are marked as intermediated and located, where the text allows, to
  the area served.
- Amounts are signed, euro-converted, and indicative; signed is not disbursed.
- Portal requests are cached and rate-limited; each page is fetched once.

## Licence

MIT (see `LICENSE`). Research code. No data is committed to the repository.
