"""Recovery — resolve operations present in the financed-operations export but
absent from the harvested panel, and scrape their project pages.

The harvest (``harvest_ids``) pages the list endpoint and can drop a small fraction
of records to pagination drift (see that module). The financed-operations export
(``data/raw/loanExport.xlsx``) is the authoritative operation list and is read in
full, so the operations missing from a harvest are exactly the export operations
with no matched page in the panel. This stage resolves each such operation's name
to a project ID through the list endpoint's free-text ``search`` parameter — the
only portal query that filters server-side on operation name — and scrapes the
resolved pages with the ordinary page parser, so recovered operations carry the
same fields as harvested ones.

An operation that the search endpoint cannot resolve is reported as unresolved
rather than dropped: some export operations (e.g. certain intermediated facilities)
have no public project page, and the distinction is recorded, not assumed.

    python scripts/recover_missing.py [config/pilot.yaml]
"""
from __future__ import annotations
import json
from pathlib import Path
from urllib.parse import quote

import pandas as pd

from . import apportion, fetch_pages, scope
from .cas_append import _norm

LIST_URL = "https://www.eib.org/provider-eib-plr/app/loans/list"
PROJECT_URL = "https://www.eib.org/en/projects/all/{}"
SEARCH_PARAMS = "pageable=true&language=EN&defaultLanguage=EN"


def missing_operations(spine: pd.DataFrame, harvested_ids_csv: str | Path,
                       score: int = 88) -> pd.DataFrame:
    """Export operations (EU-scoped) with no matched page in the harvested panel.

    Operations are identified by normalised name; a spine operation counts as
    harvested when its name key equals a harvested title key or matches one within
    the fuzzy threshold. Returns one row per unmatched operation with its name,
    signature date and year, country of record and signed amount.
    """
    from rapidfuzz import process, fuzz

    ids = pd.read_csv(harvested_ids_csv, dtype={"project_id": str})
    harvested_keys = set(ids["title"].map(_norm))

    ops = (spine.assign(name_key=spine["name"].map(_norm))
           .groupby("name_key", as_index=False)
           .agg(operation=("name", "first"),
                signature_date=("signature_date", "first"),
                sig_year=("sig_year", "first"),
                country=("country", lambda s: "; ".join(sorted(set(s)))),
                signed_eurm=("signed_eur", lambda s: round(float(s.sum()) / 1e6, 1))))

    harvested_list = list(harvested_keys)
    missing = []
    for _, r in ops.iterrows():
        k = r["name_key"]
        if k in harvested_keys:
            continue
        best = (process.extractOne(k, harvested_list, scorer=fuzz.token_sort_ratio)
                if harvested_list else None)
        if best and best[1] >= score:
            continue
        missing.append(r)
    out = pd.DataFrame(missing).reset_index(drop=True)
    print(f"[recover] {len(out)} export operations unmatched in the harvest "
          f"(of {len(ops)} EU-scoped operations)")
    return out


def _search(fetcher, term: str) -> list[dict]:
    url = f"{LIST_URL}?search={quote(term)}&{SEARCH_PARAMS}"
    payload = fetcher.get_json(url)
    return payload.get("data") or []


def resolve_id(fetcher, name: str, year=None, score: int = 88) -> dict | None:
    """Resolve an operation name to a project ID via the search endpoint.

    Returns ``{project_id, url, matched_title, match_score}`` for the best record
    at or above the fuzzy threshold, preferring a record whose signature year is
    within one year of ``year`` when given; ``None`` if nothing matches.
    """
    from rapidfuzz import fuzz

    data = _search(fetcher, name)
    if not data:
        return None
    key = _norm(name)
    cand = []
    for rec in data:
        title = rec.get("title") or ""
        sim = fuzz.token_sort_ratio(key, _norm(title))
        if sim < score:
            continue
        rec_year = None
        if rec.get("startDate"):
            from datetime import datetime, timezone
            rec_year = datetime.fromtimestamp(rec["startDate"] / 1000, tz=timezone.utc).year
        year_ok = (year is None or rec_year is None
                   or abs(int(rec_year) - int(year)) <= 1)
        cand.append((year_ok, sim, rec))
    if not cand:
        return None
    # Prefer a year-consistent candidate, then highest similarity.
    cand.sort(key=lambda t: (t[0], t[1]), reverse=True)
    _, sim, rec = cand[0]
    return {
        "project_id": str(rec.get("id")),
        "url": PROJECT_URL.format(rec.get("url") or rec.get("id")),
        "matched_title": rec.get("title"),
        "match_score": int(sim),
    }


def recover(cfg, fetcher, spine_path: str = "data/raw/loanExport.xlsx",
            score: int = 88) -> dict:
    """Resolve and scrape operations missing from the harvested panel.

    Writes three artefacts to ``data/interim``:
      recovered_ids_<slice>.csv        resolved IDs + core fields (harvest schema)
      recovered_pages_<slice>.csv      scraped + parsed pages (panel schema)
      recovery_unresolved_<slice>.csv  operations the search endpoint did not resolve

    Returns a summary dict (counts and the output paths).
    """
    slice_name = cfg["slice"]["country"].lower()
    label = cfg["slice"].get("_label", "all")
    ids_csv = Path("data/interim") / f"ids_{slice_name}_{label}.csv"
    if not ids_csv.exists():
        # Fall back to the first ids file for this slice.
        hits = sorted(Path("data/interim").glob(f"ids_{slice_name}_*.csv"))
        if not hits:
            raise FileNotFoundError(f"no harvested ids file for slice '{slice_name}'")
        ids_csv = hits[0]

    spine = apportion.load_spine(spine_path, eu_only=True)
    miss = missing_operations(spine, ids_csv, score=score)

    resolved_rows, unresolved_rows, page_rows, sig_rows = [], [], [], []
    for _, r in miss.iterrows():
        hit = resolve_id(fetcher, r["operation"], year=r.get("sig_year"), score=score)
        if hit is None:
            unresolved_rows.append({
                "operation": r["operation"], "signature_date": r["signature_date"],
                "sig_year": r["sig_year"], "country": r["country"],
                "signed_eurm": r["signed_eurm"],
            })
            continue
        resolved_rows.append({
            "project_id": hit["project_id"], "url": hit["url"],
            "title": r["operation"], "country": r["country"],
            "sector": None, "signature_date": r["signature_date"],
            "matched_title": hit["matched_title"], "match_score": hit["match_score"],
        })
        try:
            enrich = fetch_pages.parse_project(fetcher.get_text(hit["url"]),
                                               title=r["operation"])
        except Exception as e:  # noqa: BLE001 — a bad page must not abort recovery
            enrich = {"parse_error": f"{type(e).__name__}: {str(e)[:150]}"}
        for d, a in enrich.get("signatures", []):
            sig_rows.append({"project_id": hit["project_id"],
                             "signature_date": d, "amount_eur": a})
        merged = {"project_id": hit["project_id"], "url": hit["url"],
                  "title": r["operation"], "country": r["country"],
                  "signature_date": r["signature_date"], "recovered": True,
                  **{k: v for k, v in enrich.items() if k not in ("signatures", "documents")}}
        page_rows.append(merged)

    out = Path("data/interim")
    out.mkdir(parents=True, exist_ok=True)
    paths = {
        "recovered_ids": out / f"recovered_ids_{slice_name}.csv",
        "recovered_pages": out / f"recovered_pages_{slice_name}.csv",
        "unresolved": out / f"recovery_unresolved_{slice_name}.csv",
    }
    pd.DataFrame(resolved_rows).to_csv(paths["recovered_ids"], index=False, encoding="utf-8-sig")
    pd.DataFrame(page_rows).to_csv(paths["recovered_pages"], index=False, encoding="utf-8-sig")
    pd.DataFrame(unresolved_rows).to_csv(paths["unresolved"], index=False, encoding="utf-8-sig")
    if sig_rows:
        sp = out / f"recovered_signatures_{slice_name}.csv"
        pd.DataFrame(sig_rows).to_csv(sp, index=False, encoding="utf-8-sig")
        paths["recovered_signatures"] = sp

    summary = {
        "missing": len(miss),
        "resolved": len(resolved_rows),
        "unresolved": len(unresolved_rows),
        "signature_tranches": len(sig_rows),
        "paths": {k: str(v) for k, v in paths.items()},
    }
    print(f"[recover] resolved {summary['resolved']}/{summary['missing']} missing "
          f"operations to project IDs; {summary['unresolved']} unresolved "
          f"(no public page) -> {paths['recovered_pages'].name}")
    return summary
