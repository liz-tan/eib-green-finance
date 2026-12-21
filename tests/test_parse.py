"""Minimal parser tests — run: pytest -q"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eibscraper.fetch_pages import parse_project, PDF_RE   # noqa: E402
from eibscraper.join_spine import _norm                    # noqa: E402

SAMPLE = """
<html><body><main>
  <h1>WEST OF DUDDON SANDS OFFSHORE WINDFARM</h1>
  <p>The project concerns a windfarm 14 km southwest of Barrow-in-Furness.</p>
  <a href="/attachments/registers/47381054.pdf">Environmental and Social Data Sheet</a>
  <a href="/en/press/2012-release.htm">Press release</a>
</main></body></html>
"""


def test_parse_extracts_title_and_pdf():
    rec = parse_project(SAMPLE, title="WEST OF DUDDON SANDS OFFSHORE WINDFARM")
    assert "DUDDON" in rec["description_full"]
    assert rec["n_pdfs"] == 1
    assert rec["documents"][0]["href"].endswith("47381054.pdf")


def test_pdf_regex():
    assert PDF_RE.search("foo/bar.pdf")
    assert not PDF_RE.search("foo/bar.htm")


def test_norm():
    assert _norm("  Düdd?on, S.A. ") == _norm("DÜDDON SA") or _norm("Duddon  SA ") == "DUDDON SA"


def test_cas_amount_parsing():
    from eibscraper.cas_append import _num
    assert _num(1.01e-06) == 1.01e-06      # xlsx placeholder, not 1.01
    assert _num(94) == 94.0
    assert _num("- 95") == 95.0            # detached dash in PDF cell
    assert _num("450 -") == 450.0
    assert _num("-3.5") == -3.5
    assert _num("1,234.5") == 1234.5


def test_suffix_clash():
    from eibscraper.cas_append import _suffix_clash
    assert _suffix_clash("EU FUNDS CO-FINANCING 2014-2020 (EST)",
                         "EU FUNDS CO-FINANCING 2014-2020 (PT)")
    assert _suffix_clash("EU FUNDS CO-FINANCING 2014-2020 (LV)",
                         "EU FUNDS CO- FINANCING 2014- 2020 (GR)")
    assert not _suffix_clash("IDFM GREEN BOND (GBPP)", "IDFM GREEN BOND (GBPP)")
    assert not _suffix_clash("ALZETTE RIVER RENATURALISATION (NCFF)",
                             "ALZETTE RIVER RENATURALISATION")


def test_phase_clash():
    from eibscraper.cas_append import _suffix_clash
    assert _suffix_clash("ACEA SETTORE IDRICO V", "ACEA SETTORE IDRICO IV")
    assert _suffix_clash("ENAV AIR TRAFFIC CONTROL UPGRADE", "AIR TRAFFIC CONTROL UPGRADE II")
    assert not _suffix_clash("ACEA SETTORE IDRICO ROMA III", "ACEA SETTORE IDRICO ROMA III")
    assert not _suffix_clash("NORDLB RENEWABLE ENERGY 2", "NORDLB RENEWABLE ENERGY 2")
    assert not _suffix_clash("BOLT (EGFF)", "BOLT")
    assert not _suffix_clash("EU FUNDS CASTILLA Y LEON CO-FINANCING 2014-20",
                             "EU FUNDS CASTILLA Y LEON CO-FINANCING 2014- 20")


def test_climate_header_variants():
    from eibscraper.cas_append import _map_columns
    m = _map_columns(["of wich EE EURm", "Climate Action mitigation EURm",
                      "Montant du contrat en EUR", "Project n°", "Climate Change indicator (%)"])
    assert m == {"of wich EE EURm": "mit_ee_eurm",
                 "Climate Action mitigation EURm": "mitigation_eurm",
                 "Montant du contrat en EUR": "amount_eurm",
                 "Project n°": "project_number",
                 "Climate Change indicator (%)": "climate_action_pct"}
