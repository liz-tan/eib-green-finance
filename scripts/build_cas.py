#!/usr/bin/env python3
"""Build the CAS green benchmark and join it to a panel.

    python scripts/build_cas.py                        # slice from config/pilot.yaml
    python scripts/build_cas.py config/pilot.yaml      # explicit config
    python scripts/build_cas.py <panel.csv> <country>  # explicit panel and slice

Before matching, the operations resolved and scraped by scripts/recover_missing.py
(data/interim/recovered_pages_<slice>.csv) are folded into the harvested panel and
their signature tranches into the signature table, so that recovered operations are
matched, checked and reconciled as scraped operations rather than appended later as
export-only (spine-only) records. Without a recovery file the panel is used as
harvested. CAS operations renamed on the portal are then pointed to their panel
record using config/manual_overrides.yaml (cas_aliases).

Outputs:
    data/interim/cas_benchmark.csv                    consolidated project-level CAS (2018–2025)
    data/interim/panel_with_recovered_<slice>.csv     harvested panel + recovered operations
    data/interim/signatures_with_recovered_<slice>.csv
    <panel>_cas.csv                                   panel + official green % per operation
    <panel>_reconciliation.csv (in data/interim)      scrape-vs-CAS amount reconciliation
and prints the completeness check (every CAS green op in <country> for the panel's years
must appear in the panel) and the amount reconciliation.
"""
from __future__ import annotations
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eibscraper import cas_append, recover_missing   # noqa: E402


def main(panel: str | None = None, country: str | None = None,
         cfg_path: str = "config/pilot.yaml") -> None:
    # A config file given as the first argument is read as the config, not as the panel.
    if panel is not None and panel.endswith((".yaml", ".yml")):
        cfg_path, panel = panel, None
    if country is None:
        country = yaml.safe_load(Path(cfg_path).read_text(encoding="utf-8"))["slice"]["country"]
    slice_name = country.lower()
    if panel is None:
        panel = f"data/processed/pilot_projects_{slice_name}.csv"
    sig_csv = f"data/interim/signatures_{slice_name}.csv"
    out = panel.replace(".csv", "_cas.csv")
    recon = panel.replace(".csv", "_reconciliation.csv").replace("processed", "interim")

    # Recovered operations enter the panel before matching (see module docstring).
    panel_in, sig_in = recover_missing.fold_recovered(panel, sig_csv, slice_name)

    bench = cas_append.build_benchmark("data/raw")
    # CAS operations renamed on the portal are pointed to their panel record
    # (config/manual_overrides.yaml, cas_aliases).
    aliases = recover_missing.load_overrides()["cas_aliases"]
    bench = cas_append.apply_aliases(bench, panel_in, aliases)
    cas_append.match_panel(panel_in, bench, write_to=out)
    cas_append.completeness_check(panel_in, bench, country)
    cas_append.reconcile_amounts(panel_in, sig_in, bench, country, write_to=recon)
    # Append export operations with no project page as spine-only records, so the panel is
    # a complete ledger of signed operations (filter spine_only to review them).
    cas_append.merge_spine_only(out, country, bench, write_to=out)
    print(f"\nPanel with green % -> {out}")
    print(f"Amount reconciliation -> {recon}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None,
         sys.argv[2] if len(sys.argv) > 2 else None)
