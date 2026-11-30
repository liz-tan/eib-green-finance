"""Apportionment of signed amounts across countries.

The financed-operations export (``data/raw/loanExport.xlsx``) is published at
signature x country grain: an operation signed across several countries appears
as one row per country, each recording that country's own signed amount. This
module derives the per-country and per-operation quantities needed downstream
without collapsing that raw grain, so that totals remain re-cuttable and every
source row is retained for reconciliation.

Derived columns
    signed_eur          signed amount parsed to numeric EUR
    sig_year            calendar year of the signature date
    op_key              operation identity: name | signature date
    project_total_eur   sum of signed_eur over an op_key (all its country rows)
    n_countries         distinct countries on an op_key
    is_multicountry     n_countries > 1
    is_eu_aggregate     country is a pan-EU residual label, not a member state
    country_share_eur   per-country signed amount (the row value)
    country_share_pct   country_share_eur / project_total_eur

Operations are keyed on (name, signature date). Of 17,285 operation keys in the
November 2026 export, 618 (3.6%) span more than one country. The label
"EU Countries" denotes a pan-EU allocation not attributable to a single member
state and is marked rather than dropped.

Deduplication is deferred: the raw signature x country grain is preserved and the
project-level and country-level tables are derived views (``project_view``,
``country_view``), not destructive collapses.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

from . import scope

RAW_COLUMNS = {
    "Name": "name",
    "Region": "region",
    "Country or Territory": "country",
    "Sector": "sector",
    "Signature Date": "signature_date",
    "Signed Amount": "signed_amount",
    "Description": "description",
}

# Country labels that denote a multi-country or pan-EU allocation rather than a
# single member state. Extended as further aggregate labels are observed.
AGGREGATE_LABELS = {"EU Countries", "EU countries", "ACP Countries", "Several countries"}


def _to_eur(value) -> float:
    """Parse a signed-amount string (e.g. "€150,000,000") to float EUR."""
    digits = re.findall(r"[0-9]+(?:\.[0-9]+)?", str(value).replace(",", ""))
    return float(digits[0]) if digits else np.nan


def load_spine(path: str | Path, eu_only: bool = True) -> pd.DataFrame:
    """Read the financed-operations export and normalise columns and types.

    The export may be the full global download (all 197 countries and territories)
    or a pre-filtered one. With ``eu_only`` (the default) the spine is scoped to the
    EU collection scope (EU-27 + UK + the pan-EU residual; see ``scope``), so the
    full download can be used untouched and the scope is defined once in code rather
    than by filtering the file. Pass ``eu_only=False`` to retain every row.
    """
    df = pd.read_excel(path).rename(columns=RAW_COLUMNS)
    df["signed_eur"] = df["signed_amount"].map(_to_eur)
    dt = pd.to_datetime(df["signature_date"], errors="coerce", dayfirst=True)
    df["sig_year"] = dt.dt.year
    df["name"] = df["name"].astype(str).str.strip()
    df["country"] = df["country"].astype(str).str.strip()
    if eu_only:
        df = df[df["country"].map(scope.in_scope)].reset_index(drop=True)
    return df


def apportion(spine: pd.DataFrame) -> pd.DataFrame:
    """Add operation totals, country shares and grain descriptors to the spine.

    Input grain (signature x country) is preserved; the returned frame has the
    same number of rows as ``spine`` plus the derived columns.
    """
    df = spine.copy()
    df["op_key"] = df["name"] + " | " + df["signature_date"].astype(str)

    grp = df.groupby("op_key")
    df["project_total_eur"] = grp["signed_eur"].transform("sum")
    df["n_countries"] = grp["country"].transform("nunique")
    df["is_multicountry"] = df["n_countries"] > 1
    df["is_eu_aggregate"] = df["country"].isin(AGGREGATE_LABELS)

    df["country_share_eur"] = df["signed_eur"]
    with np.errstate(divide="ignore", invalid="ignore"):
        df["country_share_pct"] = (df["country_share_eur"] / df["project_total_eur"]).round(4)
    df["country_share_pct"] = df["country_share_pct"].replace([np.inf, -np.inf], np.nan)
    return df


def project_view(apportioned: pd.DataFrame) -> pd.DataFrame:
    """Operation-level view: one row per op_key. Derived, non-destructive."""
    g = apportioned.groupby("op_key")
    out = g.agg(
        name=("name", "first"),
        signature_date=("signature_date", "first"),
        sig_year=("sig_year", "first"),
        sector=("sector", lambda s: s.value_counts().index[0] if s.notna().any() else np.nan),
        project_total_eur=("project_total_eur", "first"),
        n_countries=("n_countries", "first"),
        is_multicountry=("is_multicountry", "first"),
        countries=("country", lambda s: "; ".join(sorted(set(s)))),
    ).reset_index()
    return out


def country_view(apportioned: pd.DataFrame) -> pd.DataFrame:
    """Country-level view: apportioned totals per country. Derived."""
    g = apportioned.groupby("country")
    out = g.agg(
        n_country_rows=("op_key", "size"),
        n_operations=("op_key", "nunique"),
        signed_eur_apportioned=("country_share_eur", "sum"),
    ).reset_index()
    out["signed_eurm"] = (out["signed_eur_apportioned"] / 1e6).round(1)
    return out.sort_values("signed_eur_apportioned", ascending=False).reset_index(drop=True)


def run(raw_path: str = "data/raw/loanExport.xlsx",
        out_dir: str = "data/interim") -> dict[str, Path]:
    """Apportion the spine and write the raw-grain table and the two views."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    spine = apportion(load_spine(raw_path))
    paths = {
        "spine_apportioned": out / "spine_apportioned.csv",
        "project_view": out / "spine_project_view.csv",
        "country_view": out / "spine_country_view.csv",
    }
    spine.to_csv(paths["spine_apportioned"], index=False, encoding="utf-8-sig")
    project_view(spine).to_csv(paths["project_view"], index=False, encoding="utf-8-sig")
    country_view(spine).to_csv(paths["country_view"], index=False, encoding="utf-8-sig")

    total = spine["signed_eur"].sum()
    share = spine["country_share_eur"].sum()
    print(f"[apportion] {len(spine)} rows, {spine['op_key'].nunique()} operations, "
          f"{int(spine['is_multicountry'].sum())} multi-country rows")
    print(f"[apportion] sum(signed)={total/1e9:.2f}bn; sum(country_share)={share/1e9:.2f}bn "
          f"(identity holds: {np.isclose(total, share)})")
    return paths


if __name__ == "__main__":
    run()
