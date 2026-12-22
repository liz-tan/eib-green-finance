#!/usr/bin/env python3
"""Mark operations as direct or intermediated and assign locatability tiers.

    python scripts/run_classify.py                        # slice from config/pilot.yaml
    python scripts/run_classify.py <panel.csv> <slice>    # explicit panel and slice

The input is the panel written by scripts/build_cas.py, or the harvested panel where
the former is absent. No network access is required. The tags are assigned once per
operation and joined back to the panel, whose grain (operation x signing year) is
unchanged.

Outputs:
    data/processed/pilot_projects_<slice>_classified.csv   panel + channel and tier columns
    data/interim/locatability_operations_<slice>.csv       one row per operation, for review
    data/interim/locatability_audit_<slice>.csv            random sample by tier for hand checks
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eibscraper import classify, locatability   # noqa: E402

TAGS = ["finance_channel", "channel_basis", "channel_evidence", "channel_review", "is_framework",
        "locatability_tier", "tier_basis", "asset_term", "place_candidates", "n_localities", "tier_review",
        "investment_type"]
AUDIT_PER_TIER = 15
SEED = 2026


def _default_panel(slice_name: str) -> str:
    base = Path("data/processed") / f"pilot_projects_{slice_name}.csv"
    cas = base.with_name(base.stem + "_cas.csv")
    return str(cas if cas.exists() else base)


def _cues(slice_name: str) -> dict[str, str]:
    path = Path("data/interim") / f"pdf_locations_{slice_name}.csv"
    if not path.exists():
        print(f"[classify] {path} not found; document location cues not used")
        return {}
    df = pd.read_csv(path, dtype=str).dropna(subset=["project_id", "location_cues"])
    return dict(zip(df["project_id"], df["location_cues"]))


def _summary(ops: pd.DataFrame, label: str) -> None:
    print(f"\n{label}: {len(ops)} operations")
    table = ops.groupby("locatability_tier").agg(
        operations=("title", "size"), signed_eurbn=("total_signed_eur", lambda s: round(s.sum() / 1e9, 1)),
        direct=("finance_channel", lambda s: (s == "direct").sum()),
        intermediated=("finance_channel", lambda s: (s == "intermediated").sum()),
        for_review=("tier_review", "sum")).reindex(locatability.TIERS).fillna(0)
    table["share_pct"] = (100 * table["operations"] / max(len(ops), 1)).round(1)
    print(table.to_string())
    print("Direct operations by investment type:",
          ops.loc[ops["investment_type"].ne(""), "investment_type"].value_counts().to_dict())


def main(panel_csv: str | None = None, slice_name: str | None = None,
         cfg_path: str = "config/pilot.yaml") -> None:
    if slice_name is None:
        slice_name = yaml.safe_load(Path(cfg_path).read_text(encoding="utf-8"))["slice"]["country"]
    slice_name = slice_name.lower()
    panel_csv = panel_csv or _default_panel(slice_name)
    panel = pd.read_csv(panel_csv, dtype={"project_id": str}, low_memory=False)
    panel = panel.drop(columns=TAGS, errors="ignore")
    print(f"[classify] panel {panel_csv}: {len(panel)} rows")

    # The promoter is re-read from the page text (see classify.promoter).
    panel["promoter"] = [classify.promoter(r) for r in
                         panel[["promoter", "description_full"]].to_dict("records")]

    # Export-only operations have no project ID and are identified by title.
    panel["_op"] = panel["project_id"].fillna("export:" + panel["title"].astype(str))
    if "cas_matched" in panel:
        # An operation counts as CAS-tagged when any of its signing years is matched.
        panel["cas_matched"] = panel["cas_matched"].astype(str).str.lower().eq("true")
        cas_any = panel.groupby("_op")["cas_matched"].any()
    ops = panel.drop_duplicates("_op").copy()
    ops["total_signed_eur"] = pd.to_numeric(ops["total_signed_eur"], errors="coerce")
    ops = locatability.assign_tiers(classify.classify_channel(ops), _cues(slice_name))

    out = Path("data/processed") / f"pilot_projects_{slice_name}_classified.csv"
    panel.merge(ops[["_op"] + TAGS], on="_op", how="left", validate="many_to_one") \
         .drop(columns="_op").to_csv(out, index=False, encoding="utf-8-sig")

    interim = Path("data/interim")
    if "cas_matched" in panel:
        ops["cas_matched"] = ops["_op"].map(cas_any)
    ops["page_link"] = ops.get("url")
    # Older pages publish no text, so the list description is given for the hand check.
    ops["text"] = [classify.operation_text(r)[:600] for r in ops.to_dict("records")]
    cols = [c for c in ["project_id", "page_link", "title", "country", "sector", "promoter",
                        "total_signed_eur", "cas_matched"] if c in ops] + TAGS + ["text"]
    review = interim / f"locatability_operations_{slice_name}.csv"
    ops[cols].to_csv(review, index=False, encoding="utf-8-sig")

    has_page = ops[ops["project_id"].notna()]
    audit = pd.concat([g.sample(min(AUDIT_PER_TIER, len(g)), random_state=SEED)
                       for _, g in has_page.groupby("locatability_tier")])[cols]
    for c in ("CHECK_channel_ok (Y/N)", "CHECK_tier_ok (Y/N)", "correct_tier_if_N", "notes"):
        audit[c] = ""
    audit_path = interim / f"locatability_audit_{slice_name}.csv"
    audit.to_csv(audit_path, index=False, encoding="utf-8-sig")

    print("\nFinancing channel by rule")
    print(ops.groupby(["finance_channel", "channel_basis"]).size().to_string())
    _summary(ops, "All operations")
    if "cas_matched" in ops:
        _summary(ops[ops["cas_matched"]], "CAS-tagged operations")
    print(f"\nPanel      -> {out}\nOperations -> {review}\nAudit      -> {audit_path}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None,
         sys.argv[2] if len(sys.argv) > 2 else None)
