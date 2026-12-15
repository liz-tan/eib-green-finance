"""Stage 1 — harvest project IDs (+ core fields) from the EIB backend list API.

The portal grid is served by a JSON endpoint:
    https://www.eib.org/provider-eib-plr/app/loans/list?...&pageNumber=N&itemPerPage=K
Each record carries id (project number), url, title, description (truncated),
startDate (epoch ms), amount, and primaryTags (country / region / sector).

We page the whole signed list once (cached), then filter to the configured slice
(country, and optionally years) client-side.

Harvest completeness
    The list endpoint's default order is signature-status date descending, which
    is mutable: a record's status date is revised as an operation progresses, so a
    record can move between pages during a crawl and be served twice or not at all.
    Paging a single ordering therefore drops a small, silent fraction of records.

    Two mitigations are applied. First, the list is paged twice, once descending
    and once ascending; a record displaced from a page in one ordering sits in a
    different position in the other, so the union of the two passes (deduplicated by
    project ID) recovers records missed by either pass alone. Second, the union is
    reconciled against the endpoint's reported ``totalItems``: any shortfall is
    logged and written to a report rather than passing unremarked. Records in the
    financed-operations export that remain unmatched after the harvest are resolved
    separately by ``recover_missing``.

Year selection in config -> slice:
    years: "all"                -> every available year (no year filter)
    years: [2021, 2022, 2023]   -> just those years
    year_from: 2000             -> from 2000 onward (optionally with year_to)
"""
from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import scope

LIST_URL = "https://www.eib.org/provider-eib-plr/app/loans/list"
PROJECT_URL = "https://www.eib.org/en/projects/all/{}"

# Query parameters shared by every page request. The sort direction is appended
# per pass (see ``fetch_all``); the sort column is the endpoint default and is not
# relied upon for completeness.
BASE_PARAMS = (
    "sortColumn=loanParts.loanPartStatus.statusDate"
    "&pageable=true&language=EN&defaultLanguage=EN"
    "&orLoanPartYearFrom=true&orLoanPartYearTo=true"
    "&orCountries.region=true&orCountries=true&orSectors=true"
)

# Orderings paged and unioned to recover records displaced by the mutable sort.
SORT_DIRECTIONS = ("desc", "asc")


def _tag(rec: dict, sub: str):
    for t in (rec.get("primaryTags") or []):
        if t.get("subType") == sub:
            return t.get("label"), t.get("value")
    return None, None


def _epoch_to_date(ms):
    if not ms:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).date().isoformat()


def _amount(rec: dict):
    for x in (rec.get("additionalInformation") or []):
        if isinstance(x, str) and x.strip().startswith(("€", "$", "£")):
            return x.strip()
    return None


def _row(rec: dict) -> dict:
    c_label, c_val = _tag(rec, "countries")
    r_label, _ = _tag(rec, "regions")
    s_label, s_val = _tag(rec, "sectors")
    return {
        "project_id": rec.get("id"),
        "url": PROJECT_URL.format(rec.get("url") or rec.get("id")),
        "title": rec.get("title"),
        "country": c_label, "country_code": c_val,
        "region": r_label,
        "sector": s_label, "sector_code": s_val,
        "signature_date": _epoch_to_date(rec.get("startDate")),
        "amount_text": _amount(rec),
        "description": rec.get("description"),   # may be truncated; full text on the page
    }


def _fetch_pass(fetcher, sort_dir: str, item_per_page: int) -> tuple[dict, int | None]:
    """Page one ordering of the full list. Returns ({project_id: row}, total_items).

    ``total_items`` is the endpoint's reported record count (``totalItems``), read
    from the first page; ``None`` if the endpoint does not report it.
    """
    rows: dict = {}
    total_items: int | None = None
    page = 0
    while True:
        url = (f"{LIST_URL}?{BASE_PARAMS}&sortDir={sort_dir}"
               f"&pageNumber={page}&itemPerPage={item_per_page}")
        payload = fetcher.get_json(url)
        if total_items is None:
            total_items = payload.get("totalItems")
        data = payload.get("data") or []
        if not data:
            break
        for rec in data:
            pid = rec.get("id")
            if pid is not None and pid not in rows:
                rows[pid] = _row(rec)
        print(f"[harvest_ids] sort={sort_dir} page {page}: {len(data)} records "
              f"({len(rows)} unique so far)")
        if len(data) < item_per_page:
            break
        page += 1
    return rows, total_items


def fetch_all(fetcher, item_per_page: int = 200) -> pd.DataFrame:
    """Page the full signed list in both orderings and union by project ID, cached.

    A ``_harvest_total`` attribute is attached to the returned frame carrying the
    endpoint's reported ``totalItems`` for the completeness check in ``run``.
    """
    merged: dict = {}
    totals: list[int] = []
    for sort_dir in SORT_DIRECTIONS:
        rows, total = _fetch_pass(fetcher, sort_dir, item_per_page)
        for pid, row in rows.items():
            merged.setdefault(pid, row)
        if total is not None:
            totals.append(total)
        print(f"[harvest_ids] after sort={sort_dir}: {len(merged)} unique records")

    df = pd.DataFrame(list(merged.values()))
    # Highest reported total across passes (they should agree); used by run().
    df.attrs["harvest_total"] = max(totals) if totals else None
    return df


def filter_slice(df: pd.DataFrame, s: dict) -> tuple[pd.DataFrame, str]:
    """Apply country + year(+sector) filters. Returns (filtered_df, label).

    When the configured country is a whole-EU scope sentinel (e.g. ``EU``), the
    filter keeps every operation whose country of record is within the EU scope
    (EU-27 + UK + the pan-EU residual) rather than a single country. The list API
    stamps each operation with one country of record, so this returns each
    operation once, without the duplication a per-country loop would introduce.
    """
    df = df.copy()
    df["sig_year"] = pd.to_datetime(df["signature_date"], errors="coerce").dt.year

    if scope.is_eu_scope(s["country"]):
        mask = df["country"].map(scope.in_scope)
    else:
        mask = (df["country"].str.contains(s["country"], case=False, na=False)
                | df["country_code"].fillna("").str.upper().eq(str(s["country"]).upper()))

    years = s.get("years")
    yr_from, yr_to = s.get("year_from"), s.get("year_to")
    if isinstance(years, list) and years:
        mask &= df["sig_year"].isin(set(years))
        label = f"{min(years)}-{max(years)}"
    elif yr_from or yr_to:
        lo = int(yr_from) if yr_from else int(df["sig_year"].min())
        hi = int(yr_to) if yr_to else int(df["sig_year"].max())
        mask &= df["sig_year"].between(lo, hi)
        label = f"{lo}-{hi}"
    else:  # "all" / None / empty -> no year filter
        label = "all"

    if s.get("sectors"):
        mask &= df["sector"].isin(s["sectors"])

    out = df[mask].drop(columns=["sig_year"]).reset_index(drop=True)
    return out, label


def run(cfg, fetcher) -> Path:
    s = cfg["slice"]
    ipp = cfg.get("harvest", {}).get("item_per_page", 200)
    df = fetch_all(fetcher, item_per_page=ipp)
    total_items = df.attrs.get("harvest_total")

    # Completeness check: unique records harvested vs the endpoint's reported total.
    n_harvested = df["project_id"].nunique()
    if total_items is not None:
        shortfall = int(total_items) - int(n_harvested)
        status = "complete" if shortfall <= 0 else f"SHORT by {shortfall}"
        print(f"[harvest_ids] portfolio harvested {n_harvested} unique of "
              f"{total_items} reported ({status})")
        if shortfall > 0:
            rep = Path("data/interim") / "harvest_shortfall.txt"
            rep.parent.mkdir(parents=True, exist_ok=True)
            rep.write_text(
                f"harvested_unique={n_harvested}\nreported_total={total_items}\n"
                f"shortfall={shortfall}\n"
                "Residual operations are resolved by recover_missing against the "
                "financed-operations export.\n",
                encoding="utf-8")
    else:
        print(f"[harvest_ids] portfolio harvested {n_harvested} unique "
              "(endpoint reported no total)")

    out_df, label = filter_slice(df, s)

    yrs = pd.to_datetime(out_df["signature_date"], errors="coerce").dt.year.dropna()
    span = f"{int(yrs.min())}-{int(yrs.max())}" if len(yrs) else "n/a"
    out = Path("data/interim") / f"ids_{s['country'].lower()}_{label}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    out_df.to_csv(out, index=False)
    n_unique = out_df["project_id"].nunique()
    print(f"[harvest_ids] {len(out_df)} {s['country']} records "
          f"({n_unique} unique projects; span {span}; of {len(df)} total portfolio) -> {out}")
    return out
