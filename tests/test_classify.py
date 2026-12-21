"""Financing channel and locatability tiers — run: pytest -q"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eibscraper.classify import classify_operation          # noqa: E402
from eibscraper.gazetteer import find_places                # noqa: E402
from eibscraper.locatability import tier_operation          # noqa: E402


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


def test_intermediated_is_not_locatable():
    r = tier_operation(_op("LOAN FOR SMES", "SMEs in Cork.", sector="Credit lines"))
    assert r["locatability_tier"] == "not_locatable"


def test_document_cue_marks_for_review():
    r = tier_operation(_op("GRID UPGRADE", "Upgrade of assets."), cues="located in Limerick")
    assert r["locatability_tier"] == "town_region" and r["tier_review"]


def test_unplaced_asset_marks_for_review():
    r = tier_operation(_op("ELECTRONIC SCRAP RECYCLING",
                           "Expansion of the Rönnskär copper smelter.", "Sweden"))
    assert (r["locatability_tier"], r["tier_basis"]) == ("national", "asset_without_place")
    assert r["tier_review"]


def test_places_restricted_to_country():
    assert find_places("Works in Munich.", ["Germany"])["localities"] == ["Munich"]
    assert find_places("Works in Munich.", ["Spain"])["localities"] == []
    assert find_places("Financing of energy projects", ["Germany"]) == {"localities": [], "regions": []}
