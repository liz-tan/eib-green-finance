"""Stage 3 — enrich each project from its page, MERGED onto the API row.

Keeps the reliable list-API fields (country, sector, date, amount) and adds:
  SUMMARY SHEET tab:  status, promoter, proposed_eib_finance, total_cost,
                      objectives / environmental_aspects / procurement, PDF links
  SIGNATURE(S) tab:   total_signed_eur, the per-tranche signature timeline
                      (date : amount), and the per-country / per-sector breakdowns

The signature timeline matters: a project can be signed in several tranches across
different years (e.g. 2022 + a 2026 top-up), so one signature_date understates it.
Per-tranche rows are written to a long table: data/interim/signatures_<country>.csv

Money is also parsed to numeric *_eur columns, and CSVs are written UTF-8-with-BOM
so Excel shows the € correctly.
"""
from __future__ import annotations
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
from bs4 import BeautifulSoup

PDF_RE = re.compile(r"\.pdf($|\?)", re.I)
STATUS_RE = re.compile(r"\b(Signed|Approved|Under appraisal|Dropped)\s*\|\s*(\d{1,2}/\d{1,2}/\d{4})")
EUR_RE = re.compile(r"EUR\s*[\d.,]+\s*(?:million|billion|m|bn)?", re.I)
SIG_RE = re.compile(r"^(\d{1,2}/\d{1,2}/\d{4})\s*:\s*€?\s*([\d.,]+)")
SECTIONS = ["Objectives", "Environmental aspects", "Procurement", "Technical description"]


def _sigkey(d):
    """Sort key for a d/m/yyyy signature date -> yyyymmdd. Day and month are
    not zero-padded on the portal (e.g. 4/02/2021), so the components are parsed
    rather than sliced by fixed position."""
    parts = d.split("/")
    if len(parts) == 3:
        try:
            day, mon, yr = (int(p) for p in parts)
            return f"{yr:04d}{mon:02d}{day:02d}"
        except ValueError:
            pass
    return d


def _eur_plain(s):
    s = str(s).replace(",", "")
    m = re.findall(r"[0-9]+(?:\.[0-9]+)?", s)
    return float(m[0]) if m else np.nan


def _eur_words(s):
    m = re.search(r"(\d[\d.]*)\s*(billion|bn|million|m)?", str(s), re.I)
    if not m:
        return np.nan
    try:
        v = float(m.group(1).rstrip("."))
    except ValueError:
        return np.nan
    u = (m.group(2) or "").lower()
    return v * 1e9 if u in ("billion", "bn") else v * 1e6 if u in ("million", "m") else v


def _countries(soup):
    names, codes = [], []
    for a in soup.select('a[href*="countries="]'):
        code = re.search(r"countries=([A-Za-z]{2})", a["href"])
        nm = a.get_text(" ", strip=True)
        if nm:
            names.append(nm)
        if code:
            codes.append(code.group(1).upper())
    return list(dict.fromkeys(names)), list(dict.fromkeys(codes))


def _split_description(text):
    out = {"objectives": None, "environmental_aspects": None,
           "procurement": None, "technical_description": None}
    key = {"Objectives": "objectives", "Environmental aspects": "environmental_aspects",
           "Procurement": "procurement", "Technical description": "technical_description"}
    pat = re.compile(r"(" + "|".join(re.escape(h) for h in SECTIONS) + r")")
    parts = pat.split(text)
    for i in range(1, len(parts) - 1, 2):
        h, body = parts[i].strip(), parts[i + 1].strip()
        if h in key and body:
            out[key[h]] = body[:2000]
    return out


def promoter_from_page(text):
    """Promoter named on the summary sheet, or None where the page has no summary sheet.

    The sheet prints the headings "Project name" and "Promoter - financial intermediary"
    together, followed by the project name on one line and then by the promoter on one or
    more lines, up to the proposed finance. The first line is always the project name,
    whose spelling often differs from the list title (e.g. in case or accents). The
    heading is the same on every summary sheet and does not indicate intermediation.
    """
    m = re.search(r"\nPromoter[^\n]*\n(.*?)\nProposed EIB finance", str(text), re.S)
    if not m:
        return None
    lines = [ln.strip() for ln in m.group(1).split("\n") if ln.strip()]
    return "; ".join(lines[1:]) or None


def parse_signatures(text):
    """Parse the SIGNATURE(S) tab into the per-tranche timeline (date : amount).

    Every tranche is kept, in chronological order, and also summed to
    total_signed_eur. The full list of dates/amounts is surfaced on the panel
    (signature_dates / signature_amounts) as well as in the long table.
    """
    sigs = []
    for ln in (l.strip() for l in text.splitlines() if l.strip()):
        m = SIG_RE.match(ln)
        if m:
            sigs.append((m.group(1), _eur_plain(m.group(2))))
    sigs.sort(key=lambda da: _sigkey(da[0]))
    years = sorted({d[-4:] for d, _ in sigs})
    return {
        "signatures": sigs,
        "total_signed_eur": float(np.nansum([a for _, a in sigs])) if sigs else np.nan,
        "n_signatures": len(sigs),
        "first_signature": sigs[0][0] if sigs else None,
        "last_signature": sigs[-1][0] if sigs else None,
        "signature_dates": ";".join(d for d, _ in sigs),
        "signature_amounts": ";".join("" if a != a else f"{a:.0f}" for _, a in sigs),
        "signature_years": ";".join(years),
    }


def parse_project(html, title=None):
    soup = BeautifulSoup(html, "lxml")
    main = soup.find("main") or soup
    text = main.get_text("\n", strip=True)
    rec = {}

    m = STATUS_RE.search(text)
    rec["status"] = m.group(1) if m else None
    rec["signed_date_page"] = m.group(2) if m else None

    names, codes = _countries(soup)
    rec["location_countries"] = "; ".join(names)
    rec["location_country_codes"] = "; ".join(codes)

    # summary-sheet amounts (EUR-prefixed, before the Description block)
    flat = main.get_text(" ", strip=True)
    cut = min([p for p in (flat.find("Description"), flat.find("Objectives")) if p != -1] or [len(flat)])
    amts = [re.sub(r"\s+", " ", a.strip()) for a in EUR_RE.findall(flat[:cut])]
    rec["proposed_eib_finance"] = amts[0] if len(amts) >= 1 else None
    rec["total_cost"] = amts[1] if len(amts) >= 2 else None
    rec["proposed_eib_eur"] = _eur_words(rec["proposed_eib_finance"])
    rec["total_cost_eur"] = _eur_words(rec["total_cost"])

    rec["promoter"] = promoter_from_page(text)
    rec.update(_split_description(text))
    rec["description_full"] = text[:6000]

    # SIGNATURE(S) tab
    rec.update(parse_signatures(text))

    docs = []
    for a in soup.find_all("a", href=True):
        if PDF_RE.search(a["href"]):
            href = a["href"]
            docs.append({"label": a.get_text(" ", strip=True)[:120],
                         "href": href if href.startswith("http") else f"https://www.eib.org{href}"})
    rec["documents"] = docs
    rec["n_pdfs"] = len(docs)
    return rec


def run(cfg, fetcher, ids_csv: Path) -> Path:
    ids = pd.read_csv(ids_csv, dtype={"project_id": str})
    cache = Path("data/interim/pages_json") / cfg["slice"]["country"].lower()
    cache.mkdir(parents=True, exist_ok=True)

    # The list API returns an operation once per signing year, so a project_id can
    # recur across rows. Each project page is parsed once (cached) and its per-tranche
    # signature record is emitted once per project, so tranches are not double-counted.
    records, sig_rows, parsed, seen, failures = [], [], {}, set(), []
    for _, idrow in ids.iterrows():
        pid, url = str(idrow["project_id"]), idrow["url"]
        if pid not in parsed:
            try:
                parsed[pid] = parse_project(fetcher.get_text(url), title=idrow.get("title"))
            except Exception as e:  # noqa: BLE001 — one unparseable page must not abort the run
                failures.append({"project_id": pid, "url": url,
                                 "reason": f"{type(e).__name__}: {str(e)[:150]}"})
                parsed[pid] = {}
        enrich = parsed[pid]
        if pid not in seen:
            for d, a in enrich.get("signatures", []):
                sig_rows.append({"project_id": pid, "signature_date": d, "amount_eur": a})
            seen.add(pid)
        merged = {**idrow.to_dict(), **{k: v for k, v in enrich.items() if k != "signatures"}}
        merged["amount_eur"] = _eur_plain(merged.get("amount_text"))
        (cache / f"{pid}.json").write_text(json.dumps({**merged, "documents": enrich.get("documents", [])},
                                                      ensure_ascii=False, default=str), encoding="utf-8")
        records.append(merged)

    df = pd.DataFrame(records).drop(columns=["documents"], errors="ignore")
    # Signed status is determined by the presence of a signature record, not the page
    # status field: the status line is published only on pages carrying a summary sheet
    # (absent on legacy pages and on some operations published with a signature tab only),
    # so it is a metadata-coverage indicator rather than a signed indicator.
    df["is_signed"] = (
        (pd.to_numeric(df["n_signatures"], errors="coerce").fillna(0) >= 1)
        | (pd.to_numeric(df["total_signed_eur"], errors="coerce").fillna(0) > 0)
    )
    # sanity / analysis ratios
    with np.errstate(divide="ignore", invalid="ignore"):
        df["signed_vs_proposed"] = (df["total_signed_eur"] / df["proposed_eib_eur"]).round(2)
        df["eib_share_of_cost"] = (df["total_signed_eur"] / df["total_cost_eur"]).round(3)
    df = df.replace([np.inf, -np.inf], np.nan)
    out = ids_csv.parent / ids_csv.name.replace("ids_", "pages_")
    df.to_csv(out, index=False, encoding="utf-8-sig")
    sig_out = ids_csv.parent / f"signatures_{cfg['slice']['country'].lower()}.csv"
    pd.DataFrame(sig_rows).to_csv(sig_out, index=False, encoding="utf-8-sig")
    if failures:
        fpath = ids_csv.parent / f"page_parse_failures_{cfg['slice']['country'].lower()}.csv"
        pd.DataFrame(failures).to_csv(fpath, index=False)
    uniq = df.drop_duplicates("project_id")
    print(f"[fetch_pages] enriched {uniq['project_id'].nunique()} projects ({len(df)} rows; "
          f"{int(uniq['n_pdfs'].sum())} PDFs; {len(sig_rows)} signature tranches -> {sig_out.name}; "
          f"{len(failures)} page(s) unparseable)")
    return out
