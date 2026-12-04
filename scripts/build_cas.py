#!/usr/bin/env python3
"""Build the CAS green benchmark and join it to a panel.

    python scripts/build_cas.py                       # country from config/pilot.yaml
    python scripts/build_cas.py <panel.csv> <country>  # explicit override

Outputs:
    data/interim/cas_benchmark.csv              consolidated project-level CAS (2018–2025)
    <panel>_cas.csv                             panel + official green % per operation
    <panel>_reconciliation.csv                  scrape-vs-CAS amount reconciliation
and prints the completeness check (every CAS green op in <country> for the panel's years
must appear in the panel) and the amount reconciliation.
"""
from __future__ import annotations
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eibscraper import cas_append   # noqa: E402


def main(panel: str | None = None, country: str | None = None,
         cfg_path: str = "config/pilot.yaml") -> None:
    if country is None:
        country = yaml.safe_load(Path(cfg_path).read_text(encoding="utf-8"))["slice"]["country"]
    if panel is None:
        panel = f"data/processed/pilot_projects_{country.lower()}.csv"
    bench = cas_append.build_benchmark("data/raw")
    out = panel.replace(".csv", "_cas.csv")
    cas_append.match_panel(panel, bench, write_to=out)
    cas_append.completeness_check(panel, bench, country)
    sig_csv = f"data/interim/signatures_{country.lower()}.csv"
    recon = panel.replace(".csv", "_reconciliation.csv").replace("processed", "interim")
    cas_append.reconcile_amounts(panel, sig_csv, bench, country, write_to=recon)
    # Append export operations with no project page as spine-only records, so the panel is
    # a complete ledger of signed operations (filter spine_only to review them).
    cas_append.merge_spine_only(out, country, bench, write_to=out)
    print(f"\nPanel with green % -> {out}")
    print(f"Amount reconciliation -> {recon}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None,
         sys.argv[2] if len(sys.argv) > 2 else None)
