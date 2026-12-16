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


def fold_recovered(panel_csv: str | Path, sig_csv: str | Path, slice_name: str,
                   interim: str | Path = "data/interim") -> tuple[str, str]:
    """Fold the recovered pages and signatures into the panel and signature table.

    ``recover`` writes the recovered operations to separate artefacts
    (``recovered_pages_<slice>.csv``, ``recovered_signatures_<slice>.csv``) and leaves
    the harvested panel unchanged. This function appends them, so that downstream
    stages (CAS matching, completeness, reconciliation, spine-only merge) treat a
    recovered operation as scraped rather than as export-only.

    The harvested panel holds one row per operation and signing year (the list
    endpoint's grain). A recovered page is expanded to the same grain from its parsed
    signature timeline: one row per signing year, dated at the first signature in that
    year (ISO format, as in the harvest). An operation with no parsed signature is kept
    as one row dated at its export signature date. Recovered rows are marked as
    ``recovered=True``; harvested rows as ``recovered=False``. Operations already in the
    panel (by project ID) are not appended again, so the fold is idempotent.

    The combined tables are written to ``<interim>/panel_with_recovered_<slice>.csv``
    and ``<interim>/signatures_with_recovered_<slice>.csv``; the harvested files are
    not modified. Returns the two paths, or the inputs unchanged when no recovered
    pages exist.
    """
    import numpy as np

    interim = Path(interim)
    rec_pages = interim / f"recovered_pages_{slice_name}.csv"
    rec_sigs = interim / f"recovered_signatures_{slice_name}.csv"
    if not rec_pages.exists() or rec_pages.stat().st_size < 10:
        print("[recover] no recovered pages found; panel used as harvested")
        return str(panel_csv), str(sig_csv)

    panel = pd.read_csv(panel_csv, dtype={"project_id": str}, low_memory=False)
    pages = pd.read_csv(rec_pages, dtype={"project_id": str}, low_memory=False)
    if not len(pages):
        print("[recover] recovered pages file is empty; panel used as harvested")
        return str(panel_csv), str(sig_csv)
    pages = pages[~pages["project_id"].isin(set(panel["project_id"]))]

    rows = []
    for _, r in pages.iterrows():
        base = r.to_dict()
        dates = [d for d in str(base.get("signature_dates") or "").split(";")
                 if d and d != "nan"]
        parsed = pd.to_datetime(pd.Series(dates, dtype=object), format="%d/%m/%Y",
                                errors="coerce").dropna()
        if len(parsed):
            first_in_year = parsed.groupby(parsed.dt.year).min()
            for d in first_in_year:
                rows.append({**base, "signature_date": d.date().isoformat()})
        else:
            d = pd.to_datetime(base.get("signature_date"), errors="coerce", dayfirst=True)
            rows.append({**base, "signature_date": d.date().isoformat() if pd.notna(d) else None})
    add = pd.DataFrame(rows)
    if len(add):
        n_sig = pd.to_numeric(add.get("n_signatures"), errors="coerce").fillna(0)
        total = pd.to_numeric(add.get("total_signed_eur"), errors="coerce").fillna(0)
        add["is_signed"] = (n_sig >= 1) | (total > 0)
        add["recovered"] = True
    panel["recovered"] = panel.get("recovered", False)
    panel["recovered"] = panel["recovered"].fillna(False).astype(bool)
    combined = pd.concat([panel, add], ignore_index=True).replace([np.inf, -np.inf], np.nan)

    sigs = pd.read_csv(sig_csv, dtype={"project_id": str})
    n_new_sigs = 0
    if rec_sigs.exists() and rec_sigs.stat().st_size > 10:
        rs = pd.read_csv(rec_sigs, dtype={"project_id": str})
        rs = rs[~rs["project_id"].isin(set(sigs["project_id"]))]
        n_new_sigs = len(rs)
        sigs = pd.concat([sigs, rs], ignore_index=True)

    panel_out = interim / f"panel_with_recovered_{slice_name}.csv"
    sig_out = interim / f"signatures_with_recovered_{slice_name}.csv"
    combined.to_csv(panel_out, index=False, encoding="utf-8-sig")
    sigs.to_csv(sig_out, index=False, encoding="utf-8-sig")
    print(f"[recover] folded {add['project_id'].nunique() if len(add) else 0} recovered "
          f"operations ({len(add)} operation-year rows, {n_new_sigs} signature tranches) "
          f"into the panel -> {panel_out.name}")
    return str(panel_out), str(sig_out)
