#!/usr/bin/env python3
"""Assign coordinates and NUTS 3 codes to the places named by classified operations.

    python scripts/run_geocode.py                  # slice from config/pilot.yaml
    python scripts/run_geocode.py <slice> [<nuts.geojson>]

Reads data/interim/locatability_operations_<slice>.csv, written by scripts/run_classify.py.
The NUTS 2021 boundaries are downloaded from Eurostat GISCO on the first run; all other
sources are installed packages. The output is

    data/processed/geocoded_places_<slice>.csv      one row per operation x place
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eibscraper import geocode   # noqa: E402


def main(slice_name: str | None = None, nuts_path: str | None = None,
         cfg_path: str = "config/pilot.yaml") -> None:
    if slice_name is None:
        slice_name = yaml.safe_load(Path(cfg_path).read_text(encoding="utf-8"))["slice"]["country"]
    slice_name = slice_name.lower()
    ops = pd.read_csv(Path("data/interim") / f"locatability_operations_{slice_name}.csv",
                      dtype={"project_id": str}, low_memory=False)
    geo = geocode.geocode_operations(ops, nuts_path or geocode.download_nuts())
    out = Path("data/processed") / f"geocoded_places_{slice_name}.csv"
    geo.to_csv(out, index=False, encoding="utf-8-sig")

    matched = geo[geo["geo_precision"].ne("unmatched")]
    print(f"[geocode] {len(geo)} places in {geo['project_id'].nunique()} operations; "
          f"{len(matched)} with coordinates, {int(geo['geo_review'].sum())} marked for review")
    done = matched.groupby("locatability_tier")["project_id"].nunique()
    table = pd.DataFrame({"operations": ops["locatability_tier"].value_counts(), "with_coordinates": done}) \
        .fillna(0).astype(int)
    print(table.to_string())
    print(geo.groupby(["geo_precision", "geo_basis"]).size().to_string())
    print(f"\nPlaces -> {out}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
