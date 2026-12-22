"""Financing channel and locatability tiers — run: pytest -q"""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eibscraper.classify import classify_operation          # noqa: E402
from eibscraper.gazetteer import find_places                # noqa: E402
from eibscraper.locatability import assign_tiers, tier_operation


def _op(title, objectives="", country="Ireland", sector="Energy", promoter="", **kw):
    row = {"title": title, "objectives": objectives, "country": country,
           "sector": sector, "promoter": promoter, **kw}
    return {**row, **classify_operation(row)}


@pytest.mark.parametrize("title, sector, objectives, promoter, channel, basis", [
    ("ANY TITLE", "Credit lines", "", "", "intermediated", "sector"),
    ("RABOBANK IMPACT LOAN FOR SMES AND MIDCAPS II", "Services", "", "", "intermediated", "title"),
    ("HU EXIMBANK CLIMATE ACTION MBIL", "Energy", "", "", "intermediated", "title"),
    ("ERSTE GREEN HOUSING", "Urban development", "Funds are on-lent to final beneficiaries.",
     "Erste Group Bank AG", "intermediated", "text"),
    ("GDANSK MUNICIPAL INFRASTRUCTURE III", "Urban development",
     "Framework loan financing municipal schemes in Gdansk.", "City of Gdansk", "direct", "default"),
    ("BOLT (EGFF)", "Industry", "Research and development of a mobility platform.",
     "Bolt Technology", "direct", "default"),
    ("REGION INVESTMENT PLAN", "Urban development", "The final beneficiaries are municipalities.",
     "Region of Sicily", "direct", "text_ambiguous"),
    ("COMMERZBANK PAN-EU WIND POWER PACKAGE", "Energy", "", "", "intermediated", "promoter"),
    ("SWM SANDBANK OFFSHORE WINDPARK", "Energy", "An offshore wind farm.", "STADTWERKE MUENCHEN GMBH",
     "direct", "default"),
    ("NILT (IEU FT)", "Industry", "R&D.\nAdditionality and Impact\nComplements an equity fund.",
     "NIL TECHNOLOGY APS", "direct", "default"),
    ("VIOTIA WIND PARKS", "Energy", "Two onshore wind parks.", "SPECIAL PURPOSE ENTITY(IES)/FUND",
     "direct", "default"),
    ("OLD OPERATION", "Energy", "", "", "direct", "default_no_text"),
])
def test_channel(title, sector, objectives, promoter, channel, basis):
    r = classify_operation({"title": title, "sector": sector, "objectives": objectives,
                            "promoter": promoter})
    assert (r["finance_channel"], r["channel_basis"]) == (channel, basis)


# The four operations identified as site-specific in the Ireland pilot. The titles and
# texts are paraphrased, not the portal wording.
@pytest.mark.parametrize("title, objectives", [
    ("OWENINNY WIND FARM PHASE 2", "Construction of an onshore wind farm in County Mayo."),
    ("CLONCREEN WIND FARM", "Construction of an onshore wind farm in County Offaly."),
    ("UCD CAMPUS DEVELOPMENT", "University buildings and student accommodation in Dublin."),
    ("CORK UNIVERSITY BUSINESS SCHOOL", "A new business school building in Cork."),
])
def test_pilot_sites(title, objectives):
    assert tier_operation(_op(title, objectives))["locatability_tier"] == "site"


@pytest.mark.parametrize("title, objectives, country, tier", [
    ("BRATISLAVA SUSTAINABLE REGIONAL DEVELOPMENT", "Schemes in the Bratislava region.",
     "Slovakia", "town_region"),
    ("ACEA SETTORE IDRICO V", "Water distribution network in Rome.", "Italy", "town_region"),
    ("PKP INTERCITY FLEET RENEWAL", "Purchase of electric trains.", "Poland", "national"),
    ("WIND FARMS PORTFOLIO", "Several sites across the country.", "Spain", "national"),
    # Descriptions of older operations are published in French.
    ("CMF LIVORNO", "Construction à Livourne d'une usine de charpentes métalliques.", "Italy", "site"),
    ("AEROPORTO DI CASELLE", "Modernisation de l'aéroport de Turin-Caselle (Piémont).", "Italy", "site"),
    # An asset noun governed by a preposition is not the asset financed.
    ("NURMIJARVI MUNICIPAL INFRASTRUCTURE",
     "The project will finance the Municipality of Nurmijärvi's investments in primary school facilities.",
     "Finland", "town_region"),
    # A company seat is not the investment site.
    ("ACME RDI", "ACME, headquartered in Munich, develops engines.", "Germany", "national"),
    ("WEST OF DUDDON SANDS OFFSHORE WINDFARM",
     "The windfarm lies 14 km southwest of Barrow-in-Furness.", "United Kingdom", "site"),
])
def test_tiers(title, objectives, country, tier):
    assert tier_operation(_op(title, objectives, country))["locatability_tier"] == tier


def test_intermediated_is_located_to_area_served():
    r = tier_operation(_op("LOAN FOR SMES", "Lending to SMEs in Cork.", sector="Credit lines"))
    assert (r["locatability_tier"], r["tier_basis"]) == ("town_region", "area_served")
    r = tier_operation(_op("LOAN FOR SMES", "SMEs throughout the country.", sector="Credit lines"))
    assert r["locatability_tier"] == "national"
    # A place only in the title may be part of the name of the bank.
    r = tier_operation(_op("SANTANDER FACILITY", "Loan with Santander for SMEs.", "Spain", sector="Credit lines"))
    assert r["locatability_tier"] == "national" and r["tier_review"]
    r = tier_operation(_op("CAJA NAVARRA LOAN", "Financing of SMEs.", "Spain", sector="Credit lines"))
    assert r["locatability_tier"] == "national" and r["tier_review"]
    r = tier_operation(_op("JHF ANDALUCIA", "Financing of SMEs.", "Spain", sector="Credit lines"))
    assert r["locatability_tier"] == "town_region" and r["tier_review"]


def test_document_cue_marks_for_review():
    r = tier_operation(_op("GRID UPGRADE", "Upgrade of assets."), cues="located in Limerick")
    assert r["locatability_tier"] == "town_region" and r["tier_review"]


PAGE = ("Reference\nProject name\nPromoter - financial intermediary\n"
        "Wirtschaftsfoerderung Brandenburg\n{}\nProposed EIB finance (Approximate amount)\n")


def test_promoter_is_not_the_project_name():
    r = classify_operation({"title": "WIRTSCHAFTSFOERDERUNG BRANDENBURG", "sector": "Services",
                            "promoter": "Wirtschaftsfoerderung Brandenburg", "objectives": "Grants.",
                            "description_full": PAGE.format("Investitionsbank des Landes Brandenburg")})
    assert (r["finance_channel"], r["channel_basis"]) == ("intermediated", "promoter")
    # The heading alone is not evidence of intermediation.
    r = classify_operation({"title": "WIRTSCHAFTSFOERDERUNG BRANDENBURG", "sector": "Services",
                            "objectives": "Grants.", "description_full": PAGE.format("Land Brandenburg")})
    assert r["finance_channel"] == "direct"


def test_financial_promoter_of_named_asset_is_direct():
    r = classify_operation({"title": "GENOA HOSPITAL", "sector": "Health", "promoter": "INTESA SANPAOLO SPA",
                            "objectives": "Construction of a new hospital."})
    assert r["finance_channel"] == "direct" and r["channel_review"]


def test_framework_loan_is_direct_and_marked():
    r = classify_operation({"title": "OULU URBAN INFRASTRUCTURE", "sector": "Urban development",
                            "objectives": "Multi-sectoral investment schemes of the municipality.",
                            "promoter": "OULUN KAUPUNKI"})
    assert r["finance_channel"] == "direct" and r["is_framework"]


@pytest.mark.parametrize("title, objectives, country", [
    ("VERMIO WIND PROJECTS", "Two separate onshore wind farms in Imathia and Kozani.", "Greece"),
    ("TRANVIA DE TENERIFE", "A 17 km tramway between La Laguna and Santa Cruz de Tenerife.", "Spain"),
    ("TYRRHENIAN LINK", "A 950 km long double underwater HV cable connecting Sicily with Sardinia.", "Italy"),
])
def test_named_asset(title, objectives, country):
    assert tier_operation(_op(title, objectives, country))["locatability_tier"] == "named_asset"


def test_stated_place_precedes_title():
    r = tier_operation(_op("SCOTT PESCARA", "Usine de produits en papier à Alanno (Abruzzi)", "Italy"))
    assert r["locatability_tier"] == "site" and r["place_candidates"].startswith("Alanno")


def test_plural_institutions_are_not_a_site():
    r = tier_operation(_op("UNIVERSITY RESEARCH SUPPORT", "Wage costs in public universities.", "Poland"))
    assert r["locatability_tier"] == "national"


# Cases from the second hand audit; texts abridged from the portal.
@pytest.mark.parametrize("title, objectives, country, tier", [
    ("VIOTIA WIND PARKS", "A portfolio comprising three wind farms in Viotia, Greece.", "Greece", "named_asset"),
    ("IPTO CYCLADES INTERCONNECTION", "A subsea cable grid connecting Syros, Tinos, Mykonos and Paros.",
     "Greece", "named_asset"),
    ("GDANSK ROAD INFRASTRUCTURE", "Financing of the strategic road investment Trasa Slowackiego in Gdansk.",
     "Poland", "named_asset"),
    ("ROLLS-ROYCE AERO ENGINE CONTROLS RDI", "Development of the new R&D and manufacturing centre in Solihull.",
     "United Kingdom", "site"),
    ("VESTFORBRAENDING WASTE INCINERATION II", "Waste incineration facilities on the company site near Glostrup.",
     "Denmark", "site"),
    ("VILLE DES SCIENCES HOECHST", "Construction of a multi-purpose laboratory in Höchst/Germany", "Germany", "site"),
    ("INVENTIVA - (EGFF)", "A strong pipeline of drug candidates. Activities are in Dijon.", "France", "town_region"),
    ("EDUCATION TOULOUSE", "Primary education in Toulouse, improving the school buildings.", "France", "town_region"),
    ("HAMBURG SUSTAINABLE WASTEWATER SYSTEMS",
     "Part of the investment programme of the utility of Hamburg. It concerns sewer networks and "
     "pumping stations, and improves the wastewater treatment plant.",
     "Germany", "town_region"),
])
def test_second_audit(title, objectives, country, tier):
    assert tier_operation(_op(title, objectives, country))["locatability_tier"] == tier


def test_unplaced_asset_marks_for_review():
    r = tier_operation(_op("ELECTRONIC SCRAP RECYCLING",
                           "Expansion of the Rönnskär copper smelter.", "Sweden"))
    assert (r["locatability_tier"], r["tier_basis"]) == ("national", "asset_without_place")
    assert r["tier_review"]


def test_places_restricted_to_country():
    assert find_places("Works in Munich.", ["Germany"])["localities"] == ["Munich"]
    assert find_places("Works in Munich.", ["Spain"])["localities"] == []
    assert find_places("Financing of energy projects", ["Germany"]) == {"localities": [], "regions": []}


@pytest.mark.parametrize("title, promoter", [
    ("IMMUNOLOGY RESEARCH CENTRE", "FUNDACION BANCARIA CAIXA D'ESTALVIS I PENSIONS DE BARCELONA LA CAIXA"),
    ("IBERDROLA TAMEGA WIND HYBRIDISATION", "COMPANIA ESPANOLA DE SEGUROS DE CREDITO A LA EXPORTACION SA"),
    ("SULINA CANAL BANK PROTECTION", ""),
])
def test_banking_term_without_lending_function(title, promoter):
    row = {"title": title, "promoter": promoter, "sector": "Services", "objectives": "Works at one location."}
    assert classify_operation(row)["finance_channel"] == "direct"


# Cases from the third hand audit; texts abridged from the portal.
@pytest.mark.parametrize("title, objectives, expected", [
    ("KRAKOW TRAMWAY II", "Improve the city transport through the purchase of 36 modern tram cars.", "vehicles"),
    ("RHEIN-NECKAR-TRAM 2020", "The project consists of the purchase of 80 to 100 trams.", "vehicles"),
    ("SPLIETHOFF SHIPPING RETROFIT", "The retrofitting of scrubbers to 42 cargo vessels.", "vehicles"),
    ("GRIFOLS BIOSCIENCE R&D II SPAIN", "Financing the R&D programme for new plasma proteins.", "rdi"),
    ("MONTPELLIER TRANSPORT URBAIN",
     "The project consists of the construction of a second tramway line and the purchase of 24 trams.", "fixed"),
    ("STADTENTWAESSERUNG DRESDEN 2", "Rehabilitation of the sewage system of Dresden.", "fixed"),
])
def test_investment_type(title, objectives, expected):
    ops = pd.DataFrame([_op(title, objectives, "Germany")])
    assert assign_tiers(ops).loc[0, "investment_type"] == expected
