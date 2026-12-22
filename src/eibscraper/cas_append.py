"""Consolidate the EIB Climate Action & Sustainability (CAS) detailed lists into one
project-level GREEN BENCHMARK, and join it to a scraped panel.

Project-level CAS detail is available from 2018 onward:
  - pdf   : 2018–2022 ("... lending by project" tables)
  - xlsx  : 2023–2025 (detailed-list sheet; sheet name and header row auto-detected)
Earlier files (2016–2017) are country-aggregate tables and are not read at project
level; project-level green status for those years is inferred later (backward
induction from the 2018–2025 labelled matches).

Column names vary by year and are normalised to a common schema. The EIB reported
climate action (mitigation and adaptation) from 2016 and expanded the reporting to
add environmental sustainability from 2021 (reported together as climate action and
environmental sustainability); this is an expansion of scope, not a change of
definition. The combined share, labelled "Green Finance %" in 2025 and "Climate
Action & Environmental Sustainability %" in 2021–2024, is kept as `caes_pct`, with
`climate_action_pct` and `env_sust_pct` retained separately.

Usage:
    python scripts/build_cas.py                      # build benchmark + join to the pilot panel
    # or programmatically:
    from eibscraper import cas_append
    bench = cas_append.build_benchmark("data/raw")
    cas_append.match_panel("data/processed/pilot_projects_ireland.csv", bench)
"""
from __future__ import annotations
import glob
import re
from pathlib import Path

import pandas as pd

from . import scope

try:
    import pdfplumber
except Exception:  # noqa: BLE001
    pdfplumber = None

# canonical schema. Climate-change mitigation (total and the seven sub-categories
# printed by CAS: renewable energy, energy efficiency, RDI, transport, afforestation and
# forest management, waste and wastewater GHG reduction, other) and adaptation are in
# EUR m; they are printed in every edition 2018-2025.
MIT_SUB = ["mit_re_eurm", "mit_ee_eurm", "mit_rdi_eurm", "mit_transport_eurm",
           "mit_forest_eurm", "mit_waste_eurm", "mit_other_eurm"]
CLIMATE_EURM = ["mitigation_eurm"] + MIT_SUB + ["adaptation_eurm"]
CANON = ["year", "signature_date", "country", "financing_type", "operation_name",
         "operation_description", "amount_eurm", "caes_pct", "caes_eurm",
         "env_sust_pct", "env_sust_eurm", "climate_action_pct", "climate_action_eurm",
         "mitigation_eurm", "mit_re_eurm", "mit_ee_eurm", "mit_rdi_eurm",
         "mit_transport_eurm", "mit_forest_eurm", "mit_waste_eurm", "mit_other_eurm",
         "adaptation_eurm", "project_number", "source_file"]


def _norm(s) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s).upper())


_SUFFIX_RE = re.compile(r"\(([^()]*)\)\s*$")


def _suffix(s) -> str | None:
    """Trailing parenthesised qualifier of an operation name, e.g. "EST" in
    "EU FUNDS CO-FINANCING 2014-2020 (EST)", with spaces removed; None if absent."""
    m = _SUFFIX_RE.search(str(s))
    return re.sub(r"\s+", "", m.group(1)).upper() if m else None


def _suffix_clash(a, b) -> bool:
    """True when both names end in a parenthesised qualifier and the qualifiers differ,
    or when their trailing phase numbers differ (see _phase).

    Sibling operations in a programme often differ only by such a qualifier, usually a
    country code ("(EST)" vs "(PT)", "(LV)" vs "(GR)"). _norm removes the brackets, and
    the remaining keys are similar enough to pass the fuzzy threshold, so these pairs
    are excluded from matching explicitly.
    """
    sa, sb = _suffix(a), _suffix(b)
    if sa is not None and sb is not None and sa != sb:
        return True
    return _phase(a) != _phase(b)


_ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8,
          "IX": 9, "X": 10}


def _phase(s) -> int:
    """Phase number of an operation from a trailing Roman or Arabic numeral (before any
    bracketed qualifier); an unnumbered name is phase 1. "ACEA SETTORE IDRICO V" -> 5,
    "AIR TRAFFIC CONTROL UPGRADE II" -> 2, "ENAV AIR TRAFFIC CONTROL UPGRADE" -> 1.

    Successive phases of a programme share all other words, so their keys pass the fuzzy
    threshold; a differing phase number is treated as a different operation.
    """
    # Rejoin hyphenated tokens split by PDF extraction ("2014- 20" -> "2014-20") so a
    # year range is not read as a phase number.
    t = re.sub(r"\s*-\s*", "-", _SUFFIX_RE.sub("", str(s))).strip().upper().split()
    if not t:
        return 1
    last = t[-1]
    if last in _ROMAN:
        return _ROMAN[last]
    if last.isdigit() and len(last) <= 2:
        return int(last)
    return 1


def _is_sibling(key_a: str, key_b: str, names_a: set, names_b: set) -> bool:
    """True when two similar but non-identical name keys belong to different operations.

    ``names_a`` and ``names_b`` are the full sets of name keys in the two sources being
    matched. A near match is accepted only to absorb a difference in spelling or a change
    of name between the sources. Where ``key_a`` occurs exactly in source B, or ``key_b``
    exactly in source A, that name already has its own counterpart, and the pair is two
    operations with similar names (e.g. "ROMANIA A3 MOTORWAY - RRF CO-FINANCING" and
    "ROMANIA A7 MOTORWAY - RRF CO-FINANCING"), not two spellings of one.
    """
    return key_a != key_b and (key_a in names_b or key_b in names_a)


def _in_scope_operations(bench: pd.DataFrame) -> pd.DataFrame:
    """Benchmark rows of operations with at least one CAS row in the EU scope.

    The CAS lists are global. Operations wholly outside the scope are excluded before
    matching, since the panel holds in-scope operations only and generic names recur
    across countries (e.g. "AKBANK LOAN FOR SMES AND MIDCAPS III", Turkey, and
    "CAIXABANK LOAN FOR SMES AND MIDCAPS III", Spain). All rows of a retained operation
    are kept, including any non-EU shares.
    """
    keys = set(bench.loc[bench["country"].map(scope.in_scope), "name_key"])
    return bench[bench["name_key"].isin(keys)]


def _flat(c) -> str:
    return re.sub(r"\s+", " ", str(c or "").replace("\n", " ")).strip()


def _pct(x):
    """Normalise a share to a 0–1 fraction. PDFs give '100.%' (0–100 + sign);
    xlsx give 0–1 fractions. Presence of '%' means a 0–100 value."""
    import numpy as np
    s = str(x).strip()
    if s in ("", "nan", "None", "<NA>"):
        return np.nan
    if "%" in s:
        v = re.sub(r"[^0-9.]", "", s)
        return float(v) / 100 if v not in ("", ".") else np.nan
    try:
        return float(s)
    except ValueError:
        return np.nan


def _num(x):
    """Parse an amount cell to a float.

    PDF table cells can include a stray dash beside the figure (e.g. "- 95" or
    "450 -", from a placeholder glyph in an adjacent column). A minus sign is
    therefore read as a sign only when it immediately precedes the digits
    ("-95"); a detached dash is ignored. Thousands separators are removed.

    Numeric cells (as read from the xlsx files) are returned unchanged. Their
    string form can be in scientific notation: the 2024 xlsx marks some
    framework signatures with a placeholder of 1.01e-06 EURm (about EUR 1),
    which the pattern below would otherwise read as 1.01.
    """
    import numbers
    import numpy as np
    if isinstance(x, numbers.Number) and not isinstance(x, bool):
        return float(x)
    s = str(x).replace(",", "")
    m = re.search(r"(?<![\w.])(-?)(\d+(?:\.\d+)?)", s)
    return float(m.group(1) + m.group(2)) if m else np.nan


def _climate_col(f: str) -> str | None:
    """Canonical name for a mitigation or adaptation header, else None.

    Header wording differs by edition and PDF extraction breaks words across lines
    ("CC Mitig- ation (EURm)", "of which CC Mitigatio n - RE EURm", "of which RE (EURm)").
    The header is therefore reduced to its letters before matching.
    """
    k = re.sub(r"[^a-z]", "", f)
    if "adapt" in k:
        return "adaptation_eurm"
    if k.startswith("climateactionmitigation"):  # 2017 wording
        return "mitigation_eurm"
    if k.startswith(("ofwhich", "ofwich")):  # "of wich" is a 2016 header misprint
        r = re.sub(r"^ofw?h?ich", "", k).replace("ccmitigation", "")
        r = re.sub(r"(eurm|meur)$", "", r)
        if r == "re": return "mit_re_eurm"
        if r == "ee": return "mit_ee_eurm"
        if r == "rdi": return "mit_rdi_eurm"
        if r.startswith("transport"): return "mit_transport_eurm"
        if r.startswith("afforest"): return "mit_forest_eurm"
        if r.startswith("waste"): return "mit_waste_eurm"
        if r.startswith("other"): return "mit_other_eurm"
        return None
    if k.startswith("ccmitig"):
        return "mitigation_eurm"
    return None


def _map_columns(cols: list[str]) -> dict:
    """Map messy/variant headers to canonical names by content."""
    m = {}
    for c in cols:
        f = _flat(c).lower()
        cc = _climate_col(f)
        if cc: m[c] = cc
        elif "operation name" in f: m[c] = "operation_name"
        elif "operation description" in f: m[c] = "operation_description"
        elif "country name" in f or f == "country": m[c] = "country"
        elif "signature" in f or (f.startswith("contract") and "date" in f): m[c] = "signature_date"
        elif "financing" in f and "type" in f: m[c] = "financing_type"
        elif "amount signed" in f or "montant du contrat" in f: m[c] = "amount_eurm"
        elif re.sub(r"[^a-z]", "", f).startswith("projectn"): m[c] = "project_number"
        elif "climate change indicator" in f: m[c] = "climate_action_pct"
        # green share (CA&ES / Green Finance) — check BEFORE plain climate action
        elif ("green finance" in f or ("climate action" in f and ("environmental" in f or "envio" in f or "enviro" in f))):
            m[c] = "caes_eurm" if ("eurm" in f or "meur" in f or "(eur" in f) else "caes_pct"
        elif "environmental sustainab" in f or "enviro. sustainab" in f or "envio. sustainab" in f:
            m[c] = "env_sust_eurm" if ("eurm" in f or "meur" in f) else "env_sust_pct"
        elif "climate action" in f:
            m[c] = "climate_action_eurm" if ("eurm" in f or "meur" in f) else "climate_action_pct"
    return m


_KNOWN_COUNTRIES = {re.sub(r"\s+", "", c).upper(): c
                    for c in set(scope.EU_SCOPE) | set(scope._ALIASES)}


def _fix_country(c):
    """Rejoin a country name that PDF extraction split across lines ("Netherland s",
    "Luxembour g") when the name without spaces is a known in-scope label."""
    if c is None or (isinstance(c, float) and c != c):
        return c
    s = _flat(c)
    if scope.in_scope(s):
        return s
    return _KNOWN_COUNTRIES.get(re.sub(r"\s+", "", s).upper(), s)


def _finalise(df: pd.DataFrame, year: int, src: str) -> pd.DataFrame:
    df = df.rename(columns=_map_columns(list(df.columns)))
    for col in CANON:
        if col not in df.columns:
            df[col] = pd.NA
    df = df[df["operation_name"].notna() & (df["operation_name"].astype(str).str.len() > 2)]
    # Summary tables printed after the project list (e.g. totals by sector in the 2021
    # report) parse as rows whose "operation name" is a number; they are not operations.
    df = df[df["operation_name"].astype(str).str.contains(r"[A-Za-z]", regex=True)]
    df["country"] = df["country"].map(_fix_country)
    for c in ["caes_pct", "env_sust_pct", "climate_action_pct"]:
        df[c] = df[c].map(_pct)
    for c in ["amount_eurm", "caes_eurm", "env_sust_eurm", "climate_action_eurm"] + CLIMATE_EURM:
        df[c] = df[c].map(_num)
    df["project_number"] = (df["project_number"].astype(str).str.extract(r"(\d{8})")[0]
                            if df["project_number"].notna().any() else pd.NA)
    df["source_file"] = src
    # year: prefer parsed signature date, else the file's year
    sd = pd.to_datetime(df["signature_date"], errors="coerce", dayfirst=True)
    df["year"] = sd.dt.year.fillna(year).astype(int)
    df["signature_date"] = sd.dt.date.astype(str)
    return df[CANON]


# ---------------------------------------------------------------- xlsx
def load_xlsx(path: str) -> pd.DataFrame | None:
    xl = pd.ExcelFile(path)
    sheet = next((s for s in xl.sheet_names if "detailed" in s.lower()), None)
    if not sheet:
        return None
    raw = pd.read_excel(path, sheet_name=sheet, header=None, nrows=10)
    hdr = next((i for i, r in raw.iterrows()
                if r.astype(str).str.contains("Operation Name", case=False).any()), None)
    if hdr is None:
        return None
    df = pd.read_excel(path, sheet_name=sheet, header=hdr).dropna(how="all")
    df.columns = [_flat(c) for c in df.columns]
    return _finalise(df, year=0, src=Path(path).name)


# ---------------------------------------------------------------- pdf
def load_pdf(path: str) -> pd.DataFrame | None:
    if pdfplumber is None:
        print(f"[cas_append] pdfplumber missing; cannot read {path}")
        return None
    with pdfplumber.open(path) as pdf:
        head = (pdf.pages[0].extract_text() or "").lower()
        yr_m = re.search(r"20\d{2}", head)
        year = int(yr_m.group()) if yr_m else 0
        # Project-level detection: an "Operation Name" table header in the first few
        # pages, matched without regard to case (the 2016 and 2017 reports print
        # "Operation name"). Title wording varies, so "by project" is not relied on.
        def _is_header(cells):
            return any("operation name" in c.lower() for c in cells)
        probe = False
        for p in pdf.pages[:12]:
            for t in (p.extract_tables() or []):
                if any(_is_header([_flat(c) for c in (row or [])]) for row in t):
                    probe = True; break
            if probe:
                break
        if not probe:
            return None  # aggregate (country-level) file, skip
        header_map, rows = None, []
        for p in pdf.pages:
            for t in (p.extract_tables() or []):
                for row in t:
                    if not row:
                        continue
                    cells = [_flat(c) for c in row]
                    if header_map is None:
                        if _is_header(cells):
                            header_map = {i: c for i, c in enumerate(cells)}
                        continue
                    # Column headers repeat at the top of each PDF page; they are
                    # not data rows.
                    if _is_header(cells):
                        continue
                    rows.append(cells)
    if header_map is None or not rows:
        return None
    ncol = max(len(r) for r in rows) if rows else 0
    cols = [header_map.get(i, f"col{i}") for i in range(ncol)]
    df = pd.DataFrame([r + [None] * (ncol - len(r)) for r in rows], columns=cols)
    return _finalise(df, year=year, src=Path(path).name)


# ---------------------------------------------------------------- build + match
def build_benchmark(raw_dir: str = "data/raw", write_to: str = "data/interim/cas_benchmark.csv") -> pd.DataFrame:
    frames, xlsx_years = [], set()
    for x in sorted(glob.glob(str(Path(raw_dir) / "*.xlsx"))):
        d = load_xlsx(x)
        if d is not None and len(d):
            frames.append(d); xlsx_years |= set(d.year.unique())
            print(f"[cas_append] xlsx {Path(x).name}: {len(d)} rows, years {sorted(d.year.unique())}")
    for pdf in sorted(glob.glob(str(Path(raw_dir) / "*.pdf"))):
        d = load_pdf(pdf)
        if d is None or not len(d):
            continue
        # prefer the cleaner xlsx when a year is covered by both
        if set(d.year.unique()) & xlsx_years:
            print(f"[cas_append] pdf  {Path(pdf).name}: skipped (year {sorted(d.year.unique())} already from xlsx)")
            continue
        frames.append(d); print(f"[cas_append] pdf  {Path(pdf).name}: {len(d)} rows, year {sorted(d.year.unique())}")
    if not frames:
        raise RuntimeError(f"No project-level CAS files found in {raw_dir}")
    allrows = pd.concat(frames, ignore_index=True)
    # aggregate tranches -> one row per operation (sum EURM; pct is constant per op)
    for c in ["amount_eurm", "caes_eurm", "env_sust_eurm", "climate_action_eurm"] + CLIMATE_EURM:
        allrows[c] = pd.to_numeric(allrows[c], errors="coerce")
    for c in ["caes_pct", "env_sust_pct", "climate_action_pct"]:
        allrows[c] = pd.to_numeric(allrows[c], errors="coerce")
    # EUR m fields are summed with min_count=1, so a field absent from an edition
    # (e.g. environmental sustainability before 2021) stays missing rather than 0.
    eur_sum = {c: (c, lambda s: s.sum(min_count=1))
               for c in ["caes_eurm", "env_sust_eurm", "climate_action_eurm"] + CLIMATE_EURM}
    g = (allrows.groupby(["year", "country", "operation_name"], as_index=False, dropna=False)
         .agg(signature_date=("signature_date", "first"),
              financing_type=("financing_type", "first"),
              amount_eurm=("amount_eurm", "sum"),
              caes_pct=("caes_pct", "max"),
              env_sust_pct=("env_sust_pct", "max"),
              climate_action_pct=("climate_action_pct", "max"),
              source_file=("source_file", "first"),
              project_number=("project_number", "first"),
              **eur_sum))
    g["name_key"] = g["operation_name"].map(_norm)
    Path(write_to).parent.mkdir(parents=True, exist_ok=True)
    g.to_csv(write_to, index=False)
    print(f"[cas_append] benchmark: {len(g)} operations, {g.year.min()}-{g.year.max()} -> {write_to}")
    return g


def apply_aliases(bench: pd.DataFrame, panel_csv: str, aliases: list[dict]) -> pd.DataFrame:
    """Point CAS operations renamed on the portal to their panel record.

    The CAS lists and the project pages are matched on operation name. Where an
    operation was renamed after the CAS list was published (e.g. a merged bank, or a
    revised project title), the names no longer match and the operation is reported
    as missing although its page is in the panel. ``aliases`` (from
    ``config/manual_overrides.yaml``, ``cas_aliases``) pairs a CAS operation name with
    the panel's project ID; the benchmark's name key for that operation is set to the
    panel title's key, so matching, completeness, reconciliation and the spine-only
    merge all treat the pair as one operation. Each aliased benchmark row is marked as
    ``aliased=True``.
    """
    bench = bench.copy()
    bench["aliased"] = False
    if not aliases:
        return bench
    panel = pd.read_csv(panel_csv, dtype={"project_id": str}, usecols=["project_id", "title"],
                        low_memory=False)
    title_by_id = panel.drop_duplicates("project_id").set_index("project_id")["title"]
    n = 0
    for a in aliases:
        pid, cas_name = str(a.get("project_id")), a.get("cas_operation")
        if pid not in title_by_id.index or not cas_name:
            print(f"[cas_append] alias skipped (project {pid} not in panel): {cas_name}")
            continue
        hit = bench["name_key"] == _norm(cas_name)
        bench.loc[hit, "name_key"] = _norm(title_by_id[pid])
        bench.loc[hit, "aliased"] = True
        n += int(hit.sum())
    print(f"[cas_append] {n} CAS row(s) aliased to panel titles from manual overrides")
    return bench


def match_panel(panel_csv: str, bench: pd.DataFrame, score: int = 88,
                write_to: str | None = None) -> pd.DataFrame:
    from rapidfuzz import fuzz
    panel = pd.read_csv(panel_csv).reset_index(drop=True)
    panel["year"] = pd.to_datetime(panel["signature_date"], errors="coerce").dt.year
    panel["name_key"] = panel["title"].map(_norm)
    bench = _in_scope_operations(bench).reset_index(drop=True)
    panel_keys, bench_keys = set(panel["name_key"]), set(bench["name_key"])

    # One-to-one match assigned globally by descending similarity: each CAS operation is
    # claimed by at most one panel row, so sibling operations that differ only by a short
    # suffix are not both tagged from the same CAS row. Candidates are drawn from a ±1-year
    # window, not the exact signature year, because the CAS reporting year and the scrape's
    # signature calendar year differ at the turn of the year (an early-January signing is
    # booked by CAS to the prior reporting year). The completeness check applies the same
    # window and is computed separately.
    scored = []
    for bi in bench.index:
        byr, bk = bench.at[bi, "year"], bench.at[bi, "name_key"]
        cand = panel.index[(panel["year"] >= byr - 1) & (panel["year"] <= byr + 1)]
        for pi in cand:
            pk = panel.at[pi, "name_key"]
            sim = fuzz.token_sort_ratio(pk, bk)
            if sim < score or _is_sibling(pk, bk, panel_keys, bench_keys):
                continue
            if (not bool(bench.at[bi, "aliased"]) if "aliased" in bench else True) and \
                    _suffix_clash(panel.at[pi, "title"], bench.at[bi, "operation_name"]):
                continue
            scored.append((sim, pi, bi))
    scored.sort(key=lambda t: t[0], reverse=True)
    match: dict[int, pd.Series] = {}
    used_pi, used_bi = set(), set()
    for sim, pi, bi in scored:
        if pi in used_pi or bi in used_bi:
            continue
        match[pi] = bench.loc[bi]
        used_pi.add(pi)
        used_bi.add(bi)

    attach = []
    for pi in panel.index:
        b = match.get(pi)
        if b is not None:
            attach.append({"cas_matched": True, "caes_pct": b["caes_pct"],
                           "climate_action_pct": b["climate_action_pct"],
                           "env_sust_pct": b["env_sust_pct"],
                           "cas_amount_eurm": b["amount_eurm"], "cas_caes_eurm": b["caes_eurm"],
                           "cas_climate_action_eurm": b["climate_action_eurm"],
                           "cas_env_sust_eurm": b["env_sust_eurm"],
                           **{f"cas_{c}": b[c] for c in CLIMATE_EURM},
                           "cas_operation": b["operation_name"], "cas_year": b["year"],
                           "cas_project_number": b.get("project_number")})
        else:
            attach.append({"cas_matched": False, "caes_pct": pd.NA,
                           "climate_action_pct": pd.NA, "cas_amount_eurm": pd.NA,
                           "cas_caes_eurm": pd.NA, "cas_operation": pd.NA, "cas_year": pd.NA})
    out = pd.concat([panel.reset_index(drop=True), pd.DataFrame(attach)], axis=1)
    if write_to:
        out.to_csv(write_to, index=False)
    print(f"[cas_append] panel matched to CAS: {out['cas_matched'].sum()}/{len(out)} "
          f"marked with an official green tag")
    return out


def reconcile_amounts(panel_csv: str, sig_csv: str, bench: pd.DataFrame, country: str,
                      score: int = 88, tol_eurm: float = 0.5,
                      write_to: str | None = None) -> pd.DataFrame:
    """Reconcile SCRAPED signed amounts against the CAS annual amounts, per year.

    CAS lists are annual and in EUR millions; the benchmark already sums any
    within-year tranches into one figure per (operation, year). The scrape's
    per-tranche long table gives every signature date + amount (raw EUR). So we
    line them up per (project, year):

        scrape_eurm = sum of that project's scraped tranche amounts in year Y / 1e6
        cas_eurm    = CAS amount_eurm for the matched operation in year Y

    A project signed twice in 2022 shows n_tranches=2 against one CAS 2022 figure;
    a project signed in 2022 and 2026 produces two rows. diff_eurm flags anything
    that does not line up within tol_eurm.
    """
    import numpy as np
    from rapidfuzz import process, fuzz

    # The raw panel holds one row per signing year; reconciliation is per project, so it
    # is reduced to one row per project_id. The signature table is taken as emitted by
    # fetch_pages (one tranche set per project): genuine repeated signatures on the same
    # date and amount (e.g. two equal tranches) are preserved, not deduplicated, so the
    # signature file must be produced by the current fetch_pages, which emits each set once.
    panel = pd.read_csv(panel_csv).drop_duplicates("project_id")
    panel["name_key"] = panel["title"].map(_norm)
    sigs = pd.read_csv(sig_csv)
    sigs["year"] = pd.to_datetime(sigs["signature_date"], errors="coerce", dayfirst=True).dt.year
    scrape_py = (sigs.groupby(["project_id", "year"])
                 .agg(scrape_eurm=("amount_eur", lambda s: float(s.sum()) / 1e6),
                      n_tranches=("amount_eur", "size")).reset_index())

    # Operations are selected by scope (at least one CAS row in scope), but amounts are
    # compared over all of an operation's CAS rows: the scraped amount is the operation's
    # total signed amount across all countries, so CAS rows for non-EU allocations of an
    # in-scope operation (e.g. a Norway or Switzerland share) must be counted too.
    bench_all = bench if "aliased" in bench else bench.assign(aliased=False)
    if scope.is_eu_scope(country):
        cas = bench_all[bench_all.country.map(scope.in_scope)].copy()
    else:
        cas = bench_all[bench_all.country.str.contains(country, case=False, na=False)].copy()

    # One-to-one name match: each CAS operation is claimed by at most one scraped
    # operation, assigned by descending similarity. This prevents sibling operations
    # that differ only by a short suffix (e.g. "...PF4EE FL" vs "...PF4EE CA") from both
    # matching the same CAS row, which would report one of them as a spurious shortfall.
    # CAS operations are identified by the normalised name key, not the printed name: the
    # same operation is spelt inconsistently across CAS editions (e.g. "EU FUNDS CO-
    # FINANCING 2014- 2020 (GR)" in 2021, "EU FUNDS CO-FINANCING 2014-2020 (GR)" in other
    # years). Keyed on the printed name, each spelling would be a separate CAS operation,
    # and a variant left unclaimed by its own operation could be claimed by a sibling.
    if "aliased" not in cas:
        cas = cas.assign(aliased=False)
    cas_ops = cas.drop_duplicates("name_key")[["operation_name", "name_key", "aliased"]]
    panel_keys, cas_keys = set(panel["name_key"]), set(cas_ops["name_key"])
    scored = []
    for pid, ptitle, pkey in zip(panel["project_id"], panel["title"], panel["name_key"]):
        for op, okey, al in zip(cas_ops["operation_name"], cas_ops["name_key"], cas_ops["aliased"]):
            sim = fuzz.token_sort_ratio(pkey, okey)
            if sim < score or _is_sibling(pkey, okey, panel_keys, cas_keys):
                continue
            # An alias from manual_overrides.yaml is a hand-verified link and is not
            # subject to the qualifier and phase-number guard.
            if not al and _suffix_clash(ptitle, op):
                continue
            scored.append((sim, str(pid), okey, op))
    scored.sort(key=lambda t: t[0], reverse=True)
    assigned, used_pid, used_key = {}, set(), set()
    for sim, pid, okey, op in scored:
        if pid in used_pid or okey in used_key:
            continue
        assigned[pid] = (okey, op)
        used_pid.add(pid)
        used_key.add(okey)

    rows = []
    for _, r in panel.iterrows():
        hit = assigned.get(str(r["project_id"]))
        if hit is None:
            continue
        okey, op = hit
        cas_op = bench_all[bench_all["name_key"] == okey][["year", "amount_eurm"]]
        mine = scrape_py[scrape_py["project_id"].astype(str) == str(r.get("project_id"))]
        years = sorted(set(cas_op["year"].dropna().astype(int))
                       | set(mine["year"].dropna().astype(int)))
        for y in years:
            s = mine[mine["year"] == y]
            c = cas_op[cas_op["year"] == y]
            s_amt = float(s["scrape_eurm"].sum()) if len(s) else np.nan
            c_amt = float(c["amount_eurm"].sum()) if len(c) else np.nan
            rows.append({
                "project_id": r.get("project_id"), "title": str(r["title"])[:50],
                "cas_operation": op, "year": y,
                "scrape_eurm": round(s_amt, 3) if s_amt == s_amt else np.nan,
                "n_tranches": int(s["n_tranches"].sum()) if len(s) else 0,
                "cas_eurm": round(c_amt, 3) if c_amt == c_amt else np.nan,
                "diff_eurm": round((0 if s_amt != s_amt else s_amt)
                                   - (0 if c_amt != c_amt else c_amt), 3),
            })
    rec = pd.DataFrame(rows)
    if len(rec):
        both = rec["scrape_eurm"].notna() & rec["cas_eurm"].notna()
        rec["reconciles"] = both & (rec["diff_eurm"].abs() <= tol_eurm)
        # Classify unreconciled project-years by direction. Both figures are signed
        # amounts (CAS "Contract Amount Signed" against the sum of the tranches on the
        # project page), not climate amounts. cas_higher: CAS reports more than the page;
        # cas_lower: CAS reports less. In the 17 Dec 2026 hand review, cas_lower cases were
        # CAS listing only some sub-lines or a different amount for a tranche, and 2020
        # cas_higher cases of up to EUR 1-2m were CAS rounding each line to whole EUR m.
        rec["direction"] = ""
        unrec = both & ~rec["reconciles"]
        rec.loc[unrec & (rec["diff_eurm"] < 0), "direction"] = "cas_higher"
        rec.loc[unrec & (rec["diff_eurm"] > 0), "direction"] = "cas_lower"
        # Year-boundary review flag. CAS reporting years and signature calendar years can
        # differ for tranches signed in January. Unreconciled project-years with a
        # January tranche in the same or the following year are marked as
        # review_year_boundary=True for case-by-case review. Amounts are not reassigned
        # between years: a reassignment rule could produce coincidental matches.
        sd = pd.to_datetime(sigs["signature_date"], errors="coerce", dayfirst=True)
        jan = set(zip(sigs.loc[sd.dt.month == 1, "project_id"].astype(str),
                      sd[sd.dt.month == 1].dt.year.astype(int)))
        # Only years covered by the CAS lists: outside them a scrape-only year is expected.
        cas_years = set(cas["year"].dropna().astype(int))
        unrec_any = ~rec["reconciles"] & rec["year"].astype(int).isin(cas_years)
        rec["review_year_boundary"] = [
            bool(u) and ((str(pid), int(y)) in jan or (str(pid), int(y) + 1) in jan)
            for u, pid, y in zip(unrec_any, rec["project_id"], rec["year"])]
        print(f"[reconcile] {int(rec['review_year_boundary'].sum())} unreconciled "
              f"project-years marked as review_year_boundary (January tranche in the "
              f"same or following year)")
        print(f"[reconcile] {int(rec['reconciles'].sum())}/{int(both.sum())} "
              f"project-years with both figures reconcile within €{tol_eurm}m "
              f"({len(rec)} project-years total)")
        for _, x in rec[unrec].iterrows():
            print(f"    MISMATCH [{x['year']}] {x['title']}: scrape €{x['scrape_eurm']}m "
                  f"({x['n_tranches']} tranche(s)) vs CAS €{x['cas_eurm']}m [{x['direction']}]")
        only_scrape = rec["cas_eurm"].isna().sum()
        only_cas = rec["scrape_eurm"].isna().sum()
        if only_scrape or only_cas:
            print(f"    (year present in scrape only: {only_scrape}; in CAS only: {only_cas})")
    else:
        print("[reconcile] no matched operations to reconcile")
    if write_to:
        Path(write_to).parent.mkdir(parents=True, exist_ok=True)
        rec.to_csv(write_to, index=False)
    return rec


def completeness_check(panel_csv: str, bench: pd.DataFrame, country: str, score: int = 88):
    """Every CAS green op in `country` for the panel's years should be IN the panel."""
    from rapidfuzz import process, fuzz
    panel = pd.read_csv(panel_csv)
    panel["year"] = pd.to_datetime(panel["signature_date"], errors="coerce").dt.year
    panel["name_key"] = panel["title"].map(_norm)
    # Signature years of each operation, from its full tranche list where available: a
    # small number of operations (24 of 12,922 in the 17 Dec EU panel) have a signature
    # year on the project page with no operation-year row in the panel.
    def _sig_years(r):
        ys = {int(r["year"])} if pd.notna(r["year"]) else set()
        if "signature_years" in r and pd.notna(r["signature_years"]):
            ys |= {int(y) for y in str(r["signature_years"]).split(";") if y.strip().isdigit()}
        return ys
    panel["sig_years"] = panel.apply(_sig_years, axis=1)
    yrs = set(panel["year"].dropna().astype(int))
    if scope.is_eu_scope(country):
        cas_ie = bench[bench.country.map(scope.in_scope) & bench.year.isin(yrs)]
    else:
        cas_ie = bench[(bench.country.str.contains(country, case=False, na=False)) & (bench.year.isin(yrs))]
    panel_keys, cas_keys = set(panel["name_key"]), set(bench["name_key"])
    missing = []
    for _, r in cas_ie.iterrows():
        # ±1-year window: CAS reporting year and scrape signature year differ at the turn
        # of the year, so an operation signed in early January is booked by CAS to the
        # prior year. Presence, not year agreement, is what completeness tests.
        yr = int(r["year"])
        pool = panel[panel["sig_years"].map(lambda ys: any(abs(y - yr) <= 1 for y in ys))]
        if not bool(r.get("aliased", False)):
            pool = pool[~pool["title"].map(lambda t: _suffix_clash(t, r["operation_name"]))]
        # A panel operation that is itself in the CAS lists under its own name does not
        # stand in for a missing sibling.
        pool = pool[~pool["name_key"].map(
            lambda k: _is_sibling(k, r["name_key"], panel_keys, cas_keys))]
        best = (process.extractOne(r["name_key"], pool["name_key"].tolist(),
                                   scorer=fuzz.token_sort_ratio) if len(pool) else None)
        if not best or best[1] < score:
            missing.append((r["year"], r["operation_name"]))
    print(f"[cas_append] completeness for {country}: {len(cas_ie)} CAS green ops in panel years; "
          f"{len(missing)} NOT found in scrape")
    for y, n in missing:
        print(f"    MISSING [{y}] {n}")
    return missing


def merge_spine_only(panel_cas_csv: str, country: str, bench: pd.DataFrame,
                     raw_path: str = "data/raw/loanExport.xlsx", score: int = 88,
                     write_to: str | None = None) -> pd.DataFrame:
    """Append operations present in the financed-operations export but absent from the
    scrape as spine-only records, so the panel is a complete ledger of signed operations.

    The list API (project pages) is a subset of the export: some signed operations have no
    public project page and so cannot be scraped. Such operations are added here, flagged
    ``spine_only``, carrying the fields the export provides — name, sector, country,
    signature date and apportioned signed amount — and the official green tag where the
    operation matches the CAS benchmark. They have no page enrichment (no description, no
    ESDS, no signature timeline), so they cannot be classified from page text or geocoded
    from an ESDS; ``spine_only`` marks them for downstream stages and for manual review.

    An export operation counts as scraped when its name matches a panel title exactly after
    normalisation, or within the fuzzy threshold where that title is not itself the name of
    another export operation. A respelt title therefore does not produce a spurious
    spine-only row, and a missing operation is not hidden by a similarly named one. Returns the combined panel; scraped rows carry
    ``spine_only=False``.
    """
    from rapidfuzz import process, fuzz
    from . import apportion

    panel = pd.read_csv(panel_cas_csv)
    if "spine_only" not in panel.columns:
        panel["spine_only"] = False
    panel["name_key"] = panel["title"].map(_norm)
    pkeys = set(panel["name_key"])

    spine = apportion.apportion(apportion.load_spine(raw_path))
    sub = spine if scope.is_eu_scope(country) else \
        spine[spine["country"].str.contains(country, case=False, na=False)]
    ops = (sub.assign(nm=sub["name"].astype(str).str.strip())
           .groupby(sub["name"].astype(str).str.strip().str.upper(), sort=False)
           .agg(name=("name", "first"), sector=("sector", "first"),
                signed_eur=("signed_eur", "sum"),
                countries=("country", lambda s: "; ".join(sorted(set(s.astype(str))))),
                signature_date=("signature_date", "min"))
           .reset_index(drop=True))
    ops["name_key"] = ops["name"].map(_norm)

    bench_keys = set(_in_scope_operations(bench)["name_key"])
    bench_list = list(bench_keys)
    # Panel titles that are not themselves the name of an export operation: only these
    # can be a respelling of an unmatched one.
    respelt = list(pkeys - set(ops["name_key"]))

    rows = []
    for _, o in ops.iterrows():
        k = o["name_key"]
        if k in pkeys:
            continue
        m = process.extractOne(k, respelt, scorer=fuzz.token_sort_ratio) if respelt else None
        if m and m[1] >= score:
            continue  # represented in the scrape under a near-identical title
        green = k in bench_keys
        if not green and bench_list:
            bm = process.extractOne(k, bench_list, scorer=fuzz.token_sort_ratio)
            green = bool(bm and bm[1] >= score and bm[0] not in pkeys)
        yr = pd.to_datetime(o["signature_date"], errors="coerce")
        rows.append({"title": o["name"], "sector": o["sector"], "country": o["countries"],
                     "signature_date": o["signature_date"],
                     "total_signed_eur": float(o["signed_eur"]),
                     "n_signatures": pd.NA, "is_signed": True,
                     "cas_matched": green, "spine_only": True,
                     "year": yr.year if pd.notna(yr) else pd.NA})

    spine_only = pd.DataFrame(rows)
    out = pd.concat([panel.drop(columns=["name_key"]), spine_only], ignore_index=True)
    if write_to:
        out.to_csv(write_to, index=False)
    print(f"[cas_append] spine-only operations appended: {len(spine_only)} "
          f"(of which green: {int(spine_only['cas_matched'].sum()) if len(spine_only) else 0}); "
          f"panel now {len(out)} rows")
    return out


if __name__ == "__main__":
    b = build_benchmark("data/raw")
    match_panel("data/processed/pilot_projects_ireland.csv", b,
                write_to="data/processed/pilot_projects_ireland_cas.csv")
    completeness_check("data/processed/pilot_projects_ireland.csv", b, "Ireland")
    reconcile_amounts("data/processed/pilot_projects_ireland.csv",
                      "data/interim/signatures_ireland.csv", b, "Ireland",
                      write_to="data/interim/cas_reconciliation_ireland.csv")
