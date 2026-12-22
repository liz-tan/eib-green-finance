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
rather than dropped. Unresolved does not establish that no public page exists: the
search can fail where the page title differs from the export name. Project IDs
established by hand are listed in ``config/manual_overrides.yaml`` (``recover_ids``)
and scraped with the search-resolved set.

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
                       score: int = 88, year_window: int = 1) -> pd.DataFrame:
    """Export operations (EU-scoped) with no matched page in the harvested panel.

    Operations are identified by normalised name and signature year. An export
    operation counts as harvested when a harvested record has the same name key, or
    a name key within the fuzzy threshold, and a signature year within
    ``year_window`` years. A near match is accepted only where the harvested name is
    not itself the name of another export operation: "ROMANIA A7 MOTORWAY - RRF
    CO-FINANCING" does not stand in for the A3 operation, which is a separate entry in
    the export. The year condition is required because successive phases
    of a programme are often published under one name (e.g. a 2020 and a 2025
    "EDUCATION SEINE-ET-MARNE"): matching on name alone marks the earlier phase as
    harvested when only the later one was. Returns one row per unmatched
    operation-year with its name, signature date and year, country of record and
    signed amount.
    """
    from rapidfuzz import process, fuzz

    ids = pd.read_csv(harvested_ids_csv, dtype={"project_id": str})
    ids["year"] = pd.to_datetime(ids["signature_date"], errors="coerce").dt.year
    years_by_key: dict[str, set] = {}
    for k, y in zip(ids["title"].map(_norm), ids["year"]):
        years_by_key.setdefault(k, set())
        if pd.notna(y):
            years_by_key[k].add(int(y))
    export_keys = set(spine["name"].map(_norm))
    respelt = [k for k in years_by_key if k not in export_keys]

    def _year_ok(key, year) -> bool:
        yrs = years_by_key.get(key, set())
        if pd.isna(year) or not yrs:
            return True   # no year to compare: fall back to the name match
        return any(abs(int(year) - y) <= year_window for y in yrs)

    ops = (spine.assign(name_key=spine["name"].map(_norm))
           .groupby(["name_key", "sig_year"], as_index=False, dropna=False)
           .agg(operation=("name", "first"),
                signature_date=("signature_date", "first"),
                country=("country", lambda s: "; ".join(sorted(set(s)))),
                signed_eurm=("signed_eur", lambda s: round(float(s.sum()) / 1e6, 1))))

    missing = []
    for _, r in ops.iterrows():
        k, y = r["name_key"], r["sig_year"]
        if k in years_by_key and _year_ok(k, y):
            continue
        near = (process.extract(k, respelt, scorer=fuzz.token_sort_ratio,
                                score_cutoff=score, limit=5)
                if respelt else [])
        if any(_year_ok(m[0], y) for m in near):
            continue
        missing.append(r)
    out = pd.DataFrame(missing).reset_index(drop=True)
    print(f"[recover] {len(out)} export operation-years unmatched in the harvest "
          f"(of {len(ops)} EU-scoped operation-years)")
    return out


def _search(fetcher, term: str) -> list[dict]:
    url = f"{LIST_URL}?search={quote(term)}&{SEARCH_PARAMS}"
    payload = fetcher.get_json(url)
    return payload.get("data") or []


def resolve_id(fetcher, name: str, year=None, score: int = 88,
               export_keys: set | None = None) -> dict | None:
    """Resolve an operation name to a project ID via the search endpoint.

    Returns ``{project_id, url, matched_title, match_score}`` for the best record
    at or above the fuzzy threshold, preferring a record whose signature year is
    within one year of ``year`` when given; ``None`` if nothing matches. A record whose
    title is the name of a different export operation (``export_keys``) is not accepted,
    so an operation whose own page is not returned is reported as unresolved rather than
    resolved to a sibling.
    """
    from rapidfuzz import fuzz

    data = _search(fetcher, name)
    if not data:
        return None
    key = _norm(name)
    cand = []
    for rec in data:
        title = rec.get("title") or ""
        title_key = _norm(title)
        sim = fuzz.token_sort_ratio(key, title_key)
        if sim < score or (title_key != key and title_key in (export_keys or set())):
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


def load_overrides(path: str | Path = "config/manual_overrides.yaml") -> dict:
    """Read the manual overrides file (absent file -> empty overrides)."""
    import yaml
    p = Path(path)
    if not p.exists():
        return {"recover_ids": [], "cas_aliases": []}
    d = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return {"recover_ids": d.get("recover_ids") or [],
            "cas_aliases": d.get("cas_aliases") or []}


def recover(cfg, fetcher, spine_path: str = "data/raw/loanExport.xlsx",
            score: int = 88, overrides_path: str = "config/manual_overrides.yaml") -> dict:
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
    export_keys = set(spine["name"].map(_norm))
    harvested_ids = set(pd.read_csv(ids_csv, dtype={"project_id": str})["project_id"])

    # Project IDs established by hand (config/manual_overrides.yaml, recover_ids) are
    # appended to the search-resolved set; they cover operations that the name search
    # does not return.
    manual = [m for m in load_overrides(overrides_path)["recover_ids"]
              if str(m.get("project_id")) not in harvested_ids]

    resolved_rows, unresolved_rows, page_rows, sig_rows = [], [], [], []
    already, seen_ids = 0, set()
    for _, r in miss.iterrows():
        hit = resolve_id(fetcher, r["operation"], year=r.get("sig_year"), score=score,
                         export_keys=export_keys)
        if hit is not None and (hit["project_id"] in harvested_ids
                                or hit["project_id"] in seen_ids):
            already += 1   # resolves to a page already harvested or recovered
            continue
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
            "source": "search",
        })
        seen_ids.add(hit["project_id"])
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

    for m in manual:
        pid = str(m["project_id"])
        if pid in seen_ids:
            continue
        url = PROJECT_URL.format(pid)
        try:
            enrich = fetch_pages.parse_project(fetcher.get_text(url), title=m.get("title"))
        except Exception as e:  # noqa: BLE001
            enrich = {"parse_error": f"{type(e).__name__}: {str(e)[:150]}"}
        title = m.get("title") or pid
        first = enrich.get("first_signature")
        resolved_rows.append({"project_id": pid, "url": url, "title": title,
                              "country": enrich.get("location_countries"), "sector": None,
                              "signature_date": first, "matched_title": None,
                              "match_score": None, "source": "manual"})
        for d, a in enrich.get("signatures", []):
            sig_rows.append({"project_id": pid, "signature_date": d, "amount_eur": a})
        page_rows.append({"project_id": pid, "url": url, "title": title,
                          "country": enrich.get("location_countries"),
                          "signature_date": first, "recovered": True,
                          **{k: v for k, v in enrich.items()
                             if k not in ("signatures", "documents")}})
        seen_ids.add(pid)
    # An operation recovered by hand is no longer unresolved.
    manual_keys = {_norm(m.get("title")) for m in manual if m.get("title")}
    unresolved_rows = [u for u in unresolved_rows if _norm(u["operation"]) not in manual_keys]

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
        "missing": len(miss) - already,
        "already_harvested": already,
        "manual": sum(1 for r in resolved_rows if r.get("source") == "manual"),
        "resolved": len(resolved_rows),
        "unresolved": len(unresolved_rows),
        "signature_tranches": len(sig_rows),
        "paths": {k: str(v) for k, v in paths.items()},
    }
    print(f"[recover] {already} unmatched operation-years resolve to pages already "
          f"harvested (title differs from the export name); skipped")
    print(f"[recover] resolved {summary['resolved']} operations to project IDs "
          f"({summary['manual']} from manual_overrides.yaml); {summary['unresolved']} "
          f"unresolved by name search -> {paths['recovered_pages'].name}")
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
