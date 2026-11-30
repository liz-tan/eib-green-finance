"""Quality-assurance and reconciliation checks for the collection stage.

The checks establish that a country scrape is complete and internally consistent
before it is admitted to the panel. They are designed to run per country as an
automated gate, so that the full EU collection can proceed without manual review
of each country.

Checks
    universe_reference   per-country operation counts and apportioned totals from
                         the financed-operations export (the completeness baseline)
    reconcile            scraped row and project counts against the export, per
                         country; a shortfall indicates an incomplete scrape
    fill_rates           share of non-null values for key enrichment fields; a
                         sharp deviation across countries indicates a parser fault
    sanity               row-level invariants (numeric amounts, signed <= total
                         cost, plausible signature years)

The financed-operations export is read through ``apportion.load_spine`` so that
the baseline uses the same normalisation as the apportioned panel.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from eibscraper import apportion, scope

KEY_FIELDS = [
    "title", "sector", "promoter", "status",
    "total_signed_eur", "proposed_eib_eur", "total_cost_eur",
    "n_signatures", "description_full",
]


def universe_reference(spine_apportioned: pd.DataFrame) -> pd.DataFrame:
    """Per-country baseline: operation counts and apportioned signed totals."""
    return apportion.country_view(spine_apportioned)


def missing_operations(panel_csv: str | Path, spine: pd.DataFrame, country: str) -> pd.DataFrame:
    """Export operations (by name) absent from the scrape for the country.

    Names are matched case- and whitespace-insensitively, so near-identical names may
    not pair; the result is a review aid, not a gate. Intermediated operations (sector
    "Credit lines") have no beneficiary or site and are immaterial to the treatment and
    geolocation layers.
    """
    panel = pd.read_csv(panel_csv, dtype={"project_id": str}).drop_duplicates("project_id")
    pnames = set(panel["title"].astype(str).str.strip().str.upper())
    if scope.is_eu_scope(country):
        sub = spine.copy()
    else:
        sub = spine[spine["country"].str.contains(country, case=False, na=False)].copy()
    sub["nm"] = sub["name"].astype(str).str.strip().str.upper()
    rows = []
    for nm, grp in sub.groupby("nm"):
        if nm in pnames:
            continue
        r = grp.iloc[0]
        rows.append({"operation": r["name"], "sector": r["sector"],
                     "signed_eurm": round(grp["signed_eur"].sum() / 1e6, 1),
                     "intermediated": r["sector"] == "Credit lines"})
    return pd.DataFrame(rows)


def signed_status(panel_csv: str | Path):
    """Signed count and status-field coverage for a country scrape.

    Signed status is taken from the signature record (``is_signed``, or ``n_signatures``
    on older panels), not the page status field. The status line is published only on
    pages that carry a summary sheet, so it is reported here as metadata coverage, not as
    a count of signed operations. Returns (n_projects, n_signed, n_summary_sheet, tally).
    """
    panel = pd.read_csv(panel_csv, dtype={"project_id": str}).drop_duplicates("project_id")
    n = len(panel)
    if "is_signed" in panel.columns:
        signed = panel["is_signed"].astype(str).str.lower().isin(["true", "1"]).sum()
    else:
        signed = (pd.to_numeric(panel.get("n_signatures"), errors="coerce").fillna(0) >= 1).sum()
    sheet = int(panel["promoter"].notna().sum()) if "promoter" in panel.columns else 0
    tally = panel["status"].fillna("(no summary sheet)").value_counts() if "status" in panel.columns else pd.Series(dtype=int)
    return n, int(signed), sheet, tally


def reconcile(panel_csv: str | Path, spine: pd.DataFrame, country: str) -> pd.DataFrame:
    """Compare a country scrape against the export baseline for that country.

    The scraped panel is at project x signing-year grain; the export is at
    signature x country grain. Row counts are therefore expected to be close but
    not identical. A scraped row count materially below the export row count for
    the country indicates missing operations.
    """
    panel = pd.read_csv(panel_csv, dtype={"project_id": str})
    if scope.is_eu_scope(country):
        sub = spine
    else:
        sub = spine[spine["country"].str.contains(country, case=False, na=False)]
    rec = {
        "country": country,
        "scrape_rows": len(panel),
        "scrape_projects": panel["project_id"].nunique(),
        "export_country_rows": len(sub),
        "export_operations": sub["op_key"].nunique(),
        "row_delta": len(panel) - len(sub),
    }
    rec["complete"] = rec["scrape_rows"] >= rec["export_country_rows"]
    return pd.DataFrame([rec])


def fill_rates(panel_csv: str | Path, fields: list[str] | None = None) -> pd.DataFrame:
    """Share of non-null values for key fields, over unique projects."""
    panel = pd.read_csv(panel_csv, dtype={"project_id": str})
    if "project_id" in panel.columns:
        panel = panel.drop_duplicates("project_id")
    fields = [f for f in (fields or KEY_FIELDS) if f in panel.columns]
    rates = [{"field": f, "fill_rate": round(panel[f].notna().mean(), 3),
              "n_present": int(panel[f].notna().sum())} for f in fields]
    return pd.DataFrame(rates)


def sanity(panel_csv: str | Path) -> pd.DataFrame:
    """Row-level invariants. Returns one row per check with a pass flag and count."""
    panel = pd.read_csv(panel_csv, dtype={"project_id": str}).drop_duplicates("project_id")
    checks = []

    def add(name, failing_mask):
        n = int(failing_mask.sum())
        checks.append({"check": name, "n_failing": n, "pass": n == 0})

    if "total_signed_eur" in panel:
        add("total_signed_eur is numeric and > 0",
            ~(pd.to_numeric(panel["total_signed_eur"], errors="coerce") > 0))
    if {"total_signed_eur", "total_cost_eur"} <= set(panel.columns):
        s = pd.to_numeric(panel["total_signed_eur"], errors="coerce")
        t = pd.to_numeric(panel["total_cost_eur"], errors="coerce")
        add("signed <= total cost (where both present)", (s > t) & s.notna() & t.notna())
    if "first_year" in panel:
        y = pd.to_numeric(panel["first_year"], errors="coerce")
        add("signature year in 1958..current", (y < 1958) | (y > pd.Timestamp.now().year))
    return pd.DataFrame(checks)


def run(panel_csv: str, country: str,
        raw_path: str = "data/raw/loanExport.xlsx") -> None:
    """Print the QA block for one country scrape."""
    spine = apportion.apportion(apportion.load_spine(raw_path))
    print(f"=== QA: {country} ===")
    n, signed, sheet, tally = signed_status(panel_csv)
    print(f"\n[signed] {signed}/{n} projects signed (>=1 signature record)")
    pct = (sheet / n * 100) if n else 0
    print(f"[status coverage] summary sheet present on {sheet}/{n} ({pct:.0f}%); "
          f"page-status is metadata, not a signed indicator")
    if len(tally):
        print(tally.to_string())
    print("\n[reconcile]")
    print(reconcile(panel_csv, spine, country).to_string(index=False))
    miss = missing_operations(panel_csv, spine, country)
    print("\n[in export, not in scrape]")
    print(miss.to_string(index=False) if len(miss) else "  none")
    print("\n[fill rates]")
    print(fill_rates(panel_csv).to_string(index=False))
    print("\n[sanity]")
    print(sanity(panel_csv).to_string(index=False))


if __name__ == "__main__":
    import sys
    run(sys.argv[1], sys.argv[2],
        sys.argv[3] if len(sys.argv) > 3 else "data/raw/loanExport.xlsx")
