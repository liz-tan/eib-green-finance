#!/usr/bin/env python3
"""Recover operations missing from the harvested panel.

    python scripts/recover_missing.py [config/pilot.yaml]

Reads the harvested ids file for the configured slice and the financed-operations
export, resolves export operations with no harvested page to project IDs via the
list endpoint's ``search`` parameter, and scrapes those pages. Outputs are written
to data/interim (recovered_ids / recovered_pages / recovery_unresolved). Run after
scripts/run_pilot.py and before scripts/build_cas.py so recovered pages are carried
into the benchmark join (build_cas folds them into the panel before matching).
"""
from __future__ import annotations
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eibscraper import recover_missing   # noqa: E402
from eibscraper.utils import Fetcher      # noqa: E402


def main(cfg_path: str) -> None:
    cfg = yaml.safe_load(Path(cfg_path).read_text(encoding="utf-8"))
    f = cfg["fetch"]
    fetcher = Fetcher(cache_dir=f["cache_dir"], contact=f["contact"],
                      min_delay=f["min_delay_seconds"], max_retries=f["max_retries"])
    print(f"=== RECOVERY: {cfg['slice']['country']} ===")
    summary = recover_missing.recover(cfg, fetcher)
    print(f"\nRecovered {summary['resolved']} operations "
          f"({summary['manual']} from config/manual_overrides.yaml); "
          f"{summary['unresolved']} unresolved. Next: scripts/build_cas.py.")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "config/pilot.yaml")
