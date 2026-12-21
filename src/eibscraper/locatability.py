"""Stage 8a — triage of operations by the precision at which they can be located.

The tiers are those of the Ireland pilot (November 2026), in which climate-tagged
operations were separated into those referring to a specific site, those that can be
placed to a town or region (usable at NUTS 2-3), and the remainder, with intermediated
operations treated as not locatable.

Tiers (``locatability_tier``)
    site            a single physical asset at a named place (e.g. a wind farm, hospital
                    or campus); candidate for coordinates
    town_region     a named town, city, county or region without a single site,
                    including linear infrastructure and multi-scheme programmes
                    confined to a named area; candidate for NUTS 2-3
    national        direct operation for which no sub-national place is identified
    not_locatable   intermediated operation; no public beneficiary or site

The tier records the precision that the published text is expected to support. It is
not a geocode, and a place named in a description need not be the investment site;
both are established in the geocoding stage and by manual validation.

``tier_basis`` records the rule applied, ``place_candidates`` the names on which it
rests, and ``tier_review`` marks operations for manual review: a site inferred from a
named asset with no recognised place, a place found only in document text, an
operation without descriptive text, or an unresolved financing channel.
"""
from __future__ import annotations

import re

import pandas as pd

from . import gazetteer, scope
from .classify import _clean, operation_text

TIERS = ["site", "town_region", "national", "not_locatable"]

# Singular nouns denoting one physical asset. Plurals are excluded by the trailing
# boundary, as they indicate a portfolio.
_ASSET = (r"(?:wind ?farm|wind ?park|solar (?:farm|park|plant)|(?:photovoltaic|pv) (?:plant|park)|"
          r"power (?:plant|station)|chp(?: plant)?|biomass plant|hydro(?:power|electric)? plant|"
          r"(?:waste[- ]to[- ]energy|incineration|desalination|treatment|recycling|biogas|"
          r"cogeneration|manufacturing|production|demo|demonstration|battery|assembly|steel|paper|pulp|cement) "
          r"(?:plant|facility|mill)|refinery|gigafactory|factory|paper mill|pulp mill|sawmill|"
          r"(?:lng|container|cruise|ferry|passenger|freight|intermodal) terminal|airport|"
          r"(?:sea)?port|harbour|hospital|(?:medical|health|cancer|research|science|exhibition|"
          r"conference|congress|logistics|data) cent(?:re|er)|campus|university|business school|"
          r"school|prison|courthouse|stadium|museum|library|bridge|dam|reservoir|"
          r"(?:pumped|gas|underground) storage(?: (?:plant|facility))?|interconnector station|"
          r"substation|shipyard|railway station|science park|technology park)")
ASSET_TITLE = re.compile(rf"\b{_ASSET}\b", re.I)
ASSET_TEXT = re.compile(
    rf"\b(?:an?|the|one|new|single)\s+(?:[\w\-/,.]+\s+){{0,6}}?{_ASSET}\b(?!\s*(?:sector|network|programme))", re.I)

LINEAR = re.compile(
    r"\b(?:motorway|highway|expressway|autobahn|autoroute|autostrada|autopista|ring road|"
    r"by-?pass|roads?|rail(?:way)?(?: (?:line|corridor|link|section))?|high[- ]speed|metro|"
    r"tram(?:way|line)?|light rail|pipeline|transmission|interconnector|interconnection|"
    r"distribution|grid|network|corridor|(?:a|m|e|n|s|d)\d{1,3})\b", re.I)

MULTI_TITLE = re.compile(
    r"\b(?:framework|FL|programme?|program|portfolio|various|schemes?|schools|hospitals|"
    r"plants|farms|parks|projects|municipalities|regions|nationwide|pan[- ]european|"
    r"fleet|rolling stock|RDI|R&D|co-?financing)\b", re.I)
MULTI_TEXT = re.compile(
    r"\b(?:framework loan|multi-?scheme|multiple (?:sites|schemes|locations|projects)|"
    r"(?:several|various|numerous|different) (?:sites|locations|schemes|cities|towns|"
    r"municipalities|regions|plants)|across the country|throughout (?:the country|\w+)|"
    r"nation-?wide|countrywide|(?:small and medium|small|medium)[- ]sized (?:schemes|projects))\b", re.I)

# Places given as the seat of a company are not evidence of the investment site.
SEAT = re.compile(r"\b(?:headquartere?d?|headquarters|registered|incorporated|based) (?:is |are )?in\s+[^,.;\n]{0,60}",
                  re.I)
DISTANCE = re.compile(r"\b\d+(?:[.,]\d+)?\s?km\s+(?:(?:to the\s+)?(?:north|south|east|west)[\w\- ]{0,15}\s+(?:of|from)|from|off)\s+[A-Z]")

MAX_SITE_LOCALITIES = 3          # more named localities indicate a multi-site operation


def operation_countries(row) -> list[str]:
    """Countries of an operation, from the project page or else the list record.

    Labels are split on semicolons only; the pan-EU residual names no country.
    """
    label = _clean(row.get("location_countries")) or _clean(row.get("country"))
    names = [scope.canonical(p) for p in label.split(";") if p.strip()]
    return [n for n in dict.fromkeys(names) if n not in scope.EU_AGGREGATE_LABELS]


def _union(*lists) -> list[str]:
    return list(dict.fromkeys(x for lst in lists for x in lst))


def tier_operation(row, cues: str = "") -> dict:
    """Locatability tier of one operation.

    ``row`` must include ``finance_channel`` (see ``classify``). ``cues`` is the
    location text extracted from the operation's documents by ``fetch_pdfs``.
    """
    title = _clean(row.get("title"))
    text = SEAT.sub(" ", operation_text(row))
    review = bool(row.get("channel_review"))

    def out(tier, basis, localities=(), regions=(), flag=False):
        return {"locatability_tier": tier, "tier_basis": basis,
                "place_candidates": "; ".join(_union(localities, regions)),
                "n_localities": len(localities), "tier_review": bool(flag or review)}

    if row.get("finance_channel") == "intermediated":
        return out("not_locatable", "intermediated")

    countries = operation_countries(row)
    in_title = gazetteer.find_places(title, countries, is_title=True)
    in_text = gazetteer.find_places(text, countries)
    localities = _union(in_title["localities"], in_text["localities"])
    regions = _union(in_title["regions"], in_text["regions"])

    from_document = False
    if not localities and not regions and cues:
        in_cues = gazetteer.find_places(SEAT.sub(" ", cues), countries)
        localities, regions = in_cues["localities"], in_cues["regions"]
        from_document = bool(localities or regions)

    asset_title = ASSET_TITLE.search(title)
    asset = asset_title or ASSET_TEXT.search(text)
    multi = (MULTI_TITLE.search(title) or MULTI_TEXT.search(text)
             or len(localities) > MAX_SITE_LOCALITIES)
    linear = LINEAR.search(title) and not asset_title
    placed = bool(localities or regions)

    if asset and not multi and not linear:
        if localities or DISTANCE.search(text):
            return out("site", "asset_and_place", localities, regions, from_document)
        if asset_title and regions:
            return out("site", "named_asset_in_region", localities, regions, from_document)
        if asset_title and len(countries) == 1 and len(title.split()) > len(asset_title.group(0).split()):
            return out("site", "named_asset_only", flag=True)
    if placed:
        basis = ("multi_scheme_in_area" if multi else "linear_in_area" if linear
                 else "place_without_single_asset")
        return out("town_region", basis, localities, regions, from_document)
    if not text:
        return out("national", "no_descriptive_text", flag=True)
    return out("national", "multi_country" if len(countries) > 1 else "no_place_identified")


def assign_tiers(ops: pd.DataFrame, cues: dict[str, str] | None = None) -> pd.DataFrame:
    """Return ``ops`` with the locatability columns added (one row per input row).

    ``cues`` maps project_id to the location cues extracted from its documents.
    """
    cues = cues or {}
    tags = pd.DataFrame(
        [tier_operation(r, cues.get(_clean(r.get("project_id")), "")) for r in ops.to_dict("records")],
        index=ops.index,
        columns=["locatability_tier", "tier_basis", "place_candidates", "n_localities", "tier_review"])
    return pd.concat([ops.drop(columns=tags.columns, errors="ignore"), tags], axis=1)
