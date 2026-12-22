"""Stage 8a — triage of operations by the precision at which they can be located.

The tiers are those of the Ireland pilot (November 2026), in which climate-tagged
operations were separated into those referring to a specific site, those that can be
placed to a town or region (usable at NUTS 2-3), and the remainder. ``named_asset`` was separated from ``town_region``
after the first hand audit (December 2026).

Tiers (``locatability_tier``)
    site            a single physical asset at a named place (e.g. a wind farm, hospital
                    or campus); candidate for coordinates
    named_asset     an identifiable asset that is not one point: a line (motorway,
                    railway, tramway, pipeline, cable) or two or three counted sites,
                    in named places; candidate for a line or several coordinates
    town_region     a named town, city, county or region without an identifiable asset,
                    including networks and multi-scheme programmes confined to a named
                    area; candidate for NUTS 2-3
    national        no sub-national place is identified. This records an absence of
                    evidence and does not imply that the operation covers the country

The tier is assigned independently of the financing channel. For an intermediated
operation it describes the area served by the intermediary (e.g. a regional development
bank), as the final beneficiaries and sites are not published; such operations are
therefore placed in ``town_region`` or ``national`` only, and ``finance_channel``
distinguishes them from direct operations in the same tier.

``investment_type`` marks direct operations whose investment is not fixed to a place,
irrespective of any place named: ``rdi`` (research and development programmes) and
``vehicles`` (rolling stock, vessels, aircraft and other fleets). A place recorded for
them is that of the promoter or the service area. The remaining direct operations are
marked ``fixed``; the field is empty for intermediated operations, whose final projects
are not published. It was added after the third hand audit (December 2026).

The tier records the precision that the published text is expected to support. It is
not a geocode, and a place named in a description need not be the investment site;
both are established in the geocoding stage and by manual validation.

``tier_basis`` records the rule applied, ``asset_term`` the asset identified for sites and
named assets, ``place_candidates`` the names on which the tier rests (for intermediated
operations, any region served), and ``tier_review`` marks operations for manual review: a site inferred from a
named asset with no recognised place, a single asset described without one (which may
be a site too small for the gazetteer), a place found only in document text, an
operation without descriptive text, or an unresolved financing channel.
"""
from __future__ import annotations

import re

import pandas as pd

from . import gazetteer, scope
from .classify import _clean, operation_text

TIERS = ["site", "named_asset", "town_region", "national"]

# Singular nouns denoting one physical asset. Plurals are excluded by the trailing
# boundary, as they indicate a portfolio. Descriptions of older operations are published
# in French, and titles in the language of the promoter.
_ASSET = (r"(?:wind ?farm|wind ?park|solar (?:farm|park)|(?:photovoltaic|pv) park|power station|"
          r"plant|laboratory|mill|refinery|gigafactory|factory|sawmill|steelworks|smelter|terminal|"
          r"(?:chp|cogeneration|combustion|production|manufacturing|recycling|treatment|"
          r"desalination|storage|battery) (?:unit|facility)|airport|(?:sea)?port|harbour|"
          r"hospital|clinic|(?:\w+ )?(?:r&d|(?:r&d|research) and [\w-]+|medical|health|cancer|research|science|exhibition|"
          r"conference|congress|logistics|data|shopping) cent(?:re|er)|campus|university|"
          r"(?:business |vocational )?school|prison|courthouse|stadium|museum|library|theatre|"
          r"bridge|dam|reservoir|substation|shipyard|railway station|science park|technology park)")
_ASSET_FR = (r"(?:usine|fabrique|unit[eé] de (?:production|fabrication)|centrale|raffinerie|aci[eé]rie|cimenterie|papeterie|fonderie|verrerie|"
             r"brasserie|sucrerie|laiterie|h[oô]pital|a[eé]roport|a[eé]rogare|port|barrage|"
             r"station d['’][eé]puration|parc [eé]olien|universit[eé]|mus[eé]e|complexe|gisement|"
             r"incin[eé]rateur|chantier naval|h[oô]tel)")
_ASSET_TITLE_OTHER = (r"(?:aeroporto|aeropuerto|flughafen|puerto|hafen|krankenhaus|klinikum|"
                      r"ospedale|h[oô]pital|ch[ru]|centrale|central t[eé]rmica|kraftwerk|hkw|"
                      r"universit(?:y|[aä]t|aet|[eé]|[aà])|universidad|universidade|"
                      r"politechnika|refineria|raffineria|raffinerie)")
ASSET_TITLE = re.compile(rf"\b(?:{_ASSET}|{_ASSET_TITLE_OTHER})\b", re.I)
# In running text an asset must follow an article, with adjectives but no preposition in
# between ("a new district hospital", not "the city's investments in school buildings").
_FILLER = r"(?:(?!(?:of|in|for|to|and|or|on|by|at|with|from|investments?|programme)\b)[\w\-/,.%]+\s+){0,5}?"
ASSET_TEXT = re.compile(
    rf"\b(?:an?|the|one|new|single|existing)\s+{_FILLER}{_ASSET}\b(?!['’]s|\s*(?:sector|network|programme|authority|operator|company|buildings|infrastructure))"
    rf"|(?:\b(?:une?|la|le|du|de la|nouvelle|nouveau)\s+|\b[ld]['’]\s?|^)(?:nouvel(?:le)?\s+|grande?\s+)?{_ASSET_FR}\b",
    re.I | re.M)

LINEAR = re.compile(
    r"\b(?:motorway|highway|expressway|autobahn|autoroute|autostrada|autopista|ring road|"
    r"by-?pass|roads?|rail(?:way)?(?: (?:line|corridor|link|section))?|high[- ]speed|metro|"
    r"tram(?:way|line)?|light rail|autoroutes?|routes?|roads|railways|m[eé]tro|"
    r"telephones?|telecom\w*|pipeline|transmission|interconnector|interconnection|"
    r"distribution|grid|network|corridor|(?:a|m|e|n|s|d)\d{1,3})\b", re.I)

# One line rather than a network or a road programme.
LINE_ASSET = re.compile(
    r"\b(?:motorway|expressway|autobahn|autostrada|autopista|autov[ií]a|ring road|by-?pass|"
    r"high[- ]speed (?:rail(?:way)? )?(?:line|link|rail)|(?:rail|railway|metro|tram|light rail|"
    r"underground|subway) (?:line|link|extension)|tramway|tram|tranv[ií]a|light rail|"
    r"(?:gas|oil|water|hydrogen|transmission|transport|pressure|products) ?pipelines?|"
    r"pipeline (?:between|from|section|linking|connecting)|gasline|interconnector|"
    r"(?:strategic |new |dual )?(?:road (?:axis|section|link|connection|investment)|carriageway)|"
    r"(?:submarine|subsea|undersea|underwater|hvdc?)"
    r"(?: [\w-]+){0,2} (?:cable|link)|tunnel|canal|"
    r"une (?:nouvelle )?(?:autoroute|route|ligne)|(?:de l['’]|l['’])autoroute|gazoduc|ol[eé]oduc)\b", re.I)
NETWORK = re.compile(r"\b(?:networks?|r[eé]seaux?|roads|motorways|railways|rolling stock|fleet|"
                     r"vehicles|programme|water|wastewater|housing)\b", re.I)
COUNTED_SITES = re.compile(
    r"\b(?:two|three|2|3|deux|trois) (?:[\w-]+ ){0,4}?(?:wind ?farms|(?:solar |pv )?(?:parks|plants)|"
    r"factories|mills|hospitals|campuses|airports|terminals|ports|dams|usines|centrales|"
    r"buildings|sites)\b", re.I)
# Works on facilities at one stated site.
SINGLE_SITE = re.compile(r"\b(?:on|at|within) the (?:\w+ ){0,2}site (?:near|in|of|at)\b", re.I)
# A new facility within a company's R&D programme.
NEW_FACILITY = re.compile(
    rf"\b(?:construction|development|establishment|building) of (?:an?|the|its) new\s+{_FILLER}{_ASSET}\b"
    r"|\bnew R&D and manufacturing cent(?:re|er)\b", re.I)
# A multi-annual programme of a utility or authority. An asset mentioned only in its
# description is one component among several.
INVESTMENT_PROGRAMME = re.compile(
    r"\binvestment program(?:me)?\b[^.]*\.[^.]*\b(?:networks|pumping stations|treatment (?:facilities|plants))\b", re.I)

# Plural institutions in the text contradict a single asset inferred from the title.
PLURAL_ASSETS = re.compile(r"\b(?:universities|institutions|institutes|schools|hospitals|"
                           r"(?:production )?(?:plants|facilities) (?:of|in) )", re.I)

# Location phrase of the French descriptions ("à Alanno (Abruzzi)"). It states the place
# of the works, including places too small for the gazetteer.
_NAME = r"[A-ZÀ-Ý][\w'’\-]+"
STATED_FR = re.compile(rf"\bà ({_NAME}(?:[ \-]+(?:(?:de|del|di|la|le|sur|en) )?(?:d['’])?{_NAME}){{0,3}})(?=\s*(?:[(.,;]|$))", re.M)

MULTI_TITLE = re.compile(
    r"\b(?:framework|FL|programme?|program|portfolio|various|schemes?|schools|hospitals|"
    r"plants|farms|parks|projects|municipalities|regions|nationwide|pan[- ]european|"
    r"fleet|rolling stock|RDI|R&D|co-?financing)\b", re.I)
MULTI_TEXT = re.compile(
    r"\b(?:framework loan|multi-?scheme|multiple (?:sites|schemes|locations|projects)|"
    r"(?:several|various|numerous|different) (?:sites|locations|schemes|cities|towns|"
    r"municipalities|regions|plants|universities|production facilities)|a number of (?:\w+ )?(?:facilities|sites|plants)|across the country|throughout (?:the country|\w+)|"
    r"(?:dans|sur) (?:tout le|l['’]ensemble du) (?:pays|territoire)|two plants|"
    r"nation-?wide|countrywide|(?:small and medium|small|medium)[- ]sized (?:schemes|projects))\b", re.I)

# Places given as the seat of a company are not evidence of the investment site.
SEAT = re.compile(r"\b(?:headquartere?d?|headquarters|registered|incorporated|based) (?:is |are )?in\s+[^,.;\n]{0,60}",
                  re.I)
DISTANCE = re.compile(r"\b\d+(?:[.,]\d+)?\s?km\s+(?:(?:to the\s+)?(?:north|south|east|west)[\w\- ]{0,15}\s+(?:of|from)|from|off)\s+[A-Z]")

# Commercial and savings banks named after a region often lend beyond it.
BANK_NAME = re.compile(r"\b(?:bank|banca|banco|banque|\w+bank|caja|caixa|cassa|caisse|cr|hypo|sparkasse|"
                       r"cari\w+)\b", re.I)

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


def stated_places(text: str, countries=()) -> list[str]:
    """Places given in the location phrase of a description.

    English descriptions give the place with its country ("in Viotia, Greece").
    """
    names = [m.strip() for m in STATED_FR.findall(text)]
    for country in countries:
        label = re.escape(country.removeprefix("The "))
        names += re.findall(rf"\b(?:in|near|at) ({_NAME}(?:[ \-]{_NAME}){{0,3}})(?:,\s*|\s*/\s*){label}\b(?!['’])", text)
    return [n for n in dict.fromkeys(names) if gazetteer.fold(n) not in gazetteer.COUNTRY_KEYS]


# Acquisition or renewal of vehicles, as distinct from works on the infrastructure they use.
_VEHICLE = (r"(?:rolling stock|trams?|tram ?cars|tram ?trains|trains?|trainsets?|tram sets|locomotives?|wagons|"
            r"railcars?|metro cars|multiple units|buses|coaches|aircraft|airplanes|helicopters?|airbus|boeing|vessels?|"
            r"ships?|ferr(?:y|ies)|fleet|avions?|navires?|rames|mat[eé]riel roulant|flotte)")
VEHICLES = re.compile(
    rf"\b(?:purchase|acquisition|procurement|renewal|replacement|retrofit(?:ting|ment)?|modernisation|supply|"
    rf"construction|achat|renouvellement|renforcement)(?: partiel(?:le)?)? (?:of|de|d['’]|des|du|de la)\s?"
    rf"(?:(?!(?:line|infrastructure|station|depot|terminal|network|system)\b)[\w'’,.+()\-]+ ){{0,8}}?{_VEHICLE}\b", re.I)
VEHICLES_TITLE = re.compile(r"\b(?:rolling stock|fleet|trams|trains|tramtrains|locomotives?|aircraft|vessels?|ferry|ferries|ships?|"
                            r"shipping|buses|airbus|boeing|materiel roulant|material rodante)\b(?! (?:and|&) infra)", re.I)
# Works at fixed locations, alone or alongside the vehicles; mixed operations are fixed.
FIXED_WORKS = re.compile(
    r"\b(?:construction (?!d['’]un (?:nouvel? )?(?:navire|avion)|of (?:(?:an?|the|new|\w+) ){0,3}(?:vessel|ferry|ship))|"
    r"extension|electrification|[eé]lectrification|track renewal|tunnels?|\d+(?:[.,]\d+)? ?km (?:of|de|long|extension)|"
    r"ligne \d|ligne de (?:m[eé]tro|tram)|r[eé]alisation de|infrastructure works|(?:network|tramway|rail|tram) infrastructure|"
    r"new (?:line|depot)|schemes?|twin-track|composantes)", re.I)
RDI_TITLE = re.compile(r"\b(?:RDI|R ?& ?D|R\+D|F&E|research (?:and|&) development|ricerca e sviluppo)\b", re.I)
RDI_TEXT = re.compile(r"\b(?:R&D|RDI|research,? (?:(?:and|&) )?development|recherche et (?:de )?d[eé]veloppement)\b", re.I)
RDI_FACILITY = re.compile(r"\b(?:cent(?:re|er)|institutes?|laborator(?:y|ies)|facilit(?:y|ies)|buildings?|campus|"
                          r"universit\w+|plants?|factory)\b", re.I)


def is_vehicle_purchase(title: str, text: str) -> bool:
    """Whether an operation finances vehicles only, without works at a fixed location."""
    return bool((VEHICLES.search(text[:400]) or VEHICLES_TITLE.search(title))
                and not FIXED_WORKS.search(text[:500]))


def investment_type(row, tier: str) -> str:
    """Whether a direct operation is fixed to a place, or finances RDI or vehicles."""
    if row.get("finance_channel") == "intermediated":
        return ""
    title, text = _clean(row.get("title")), operation_text(row)
    if tier not in ("site", "named_asset") and (
            RDI_TITLE.search(title)
            or RDI_TEXT.search(text[:400]) and not RDI_FACILITY.search(text[:400])
            and not row.get("is_framework")):
        return "rdi"
    if tier != "site" and is_vehicle_purchase(title, text):
        return "vehicles"
    return "fixed"


def _is_located(place: str, text: str) -> bool:
    """Whether the text introduces ``place`` as a location rather than as a name."""
    return re.search(rf"\b(?:in|en|a|dans|around|near|cit(?:y|ies) of|municipality of|province of|"
                     rf"region of|area of|ville de) (?:the |la |le )?(?:\w+ (?:of|and|et|de) )?"
                     rf"{re.escape(gazetteer.fold(place))}\b", gazetteer.fold(text)) is not None


def tier_operation(row, cues: str = "") -> dict:
    """Locatability tier of one operation.

    ``row`` must include ``finance_channel`` (see ``classify``). ``cues`` is the
    location text extracted from the operation's documents by ``fetch_pdfs``.
    """
    title = _clean(row.get("title"))
    text = SEAT.sub(" ", operation_text(row))
    review = bool(row.get("channel_review"))

    def out(tier, basis, localities=(), regions=(), flag=False):
        # The matched asset term; the place alone understates the precision of a site.
        term = ((ASSET_TITLE.search(title) or LINE_ASSET.search(title) or ASSET_TEXT.search(text)
                 or LINE_ASSET.search(text) or COUNTED_SITES.search(text)
                 or SINGLE_SITE.search(text))
                if tier in ("site", "named_asset") else None)
        return {"asset_term": re.sub(r"\s+", " ", term.group(0)).strip() if term else "",
                "locatability_tier": tier, "tier_basis": basis,
                "place_candidates": "; ".join(_union(localities, regions)),
                "n_localities": len(localities), "tier_review": bool(flag or review)}

    countries = operation_countries(row)
    in_title = gazetteer.find_places(title, countries, is_title=True)
    in_text = gazetteer.find_places(text, countries)
    if row.get("finance_channel") == "intermediated":
        in_text = gazetteer.find_places(re.sub(r"\bBank of Scotland\b", " ", text), countries)
        # A place in the description delimits the area served, not an investment site.
        # Banks are often named after a town (Santander, Sabadell), so a town is accepted
        # only where a preposition or area noun introduces it.
        served = [x for x in in_text["localities"] if _is_located(x, text)]
        if served or in_text["regions"]:
            return out("town_region", "area_served", served, in_text["regions"])
        # A NUTS 3 region named after its main town (Napoli) is treated as the town.
        town_like = [x for x in in_title["regions"] if gazetteer.is_locality(x, countries)]
        areas = [x for x in in_title["regions"] if x not in town_like]
        if areas and BANK_NAME.search(title):
            return out("national", "region_in_bank_name", regions=areas, flag=True)
        if areas:
            return out("town_region", "area_in_title_only", regions=areas, flag=True)
        towns = _union(in_text["localities"], in_title["localities"], town_like)
        if towns:
            return out("national", "town_in_bank_name", towns, flag=True)
        return out("national", "intermediated_no_area" if text else "no_descriptive_text")
    # Places in the text precede those in the title, which may name the company's town.
    localities = _union(in_text["localities"], in_title["localities"])
    regions = _union(in_text["regions"], in_title["regions"])
    known = {gazetteer.fold(x) for x in localities + regions}
    for name in stated_places(text, countries):
        hit = gazetteer.find_places(name, countries)
        if not hit["localities"] and not hit["regions"] and gazetteer.fold(name) not in known:
            localities = [name] + localities

    from_document = False
    if not localities and not regions and cues:
        in_cues = gazetteer.find_places(SEAT.sub(" ", cues), countries)
        localities, regions = in_cues["localities"], in_cues["regions"]
        from_document = bool(localities or regions)

    asset_title = ASSET_TITLE.search(title)
    asset = asset_title or ASSET_TEXT.search(text)
    if not asset and SINGLE_SITE.search(text):
        asset = SINGLE_SITE.search(text)
    new_facility = NEW_FACILITY.search(text) if re.search(r"\b(?:RDI|R&D)\b", title) else None
    if new_facility and len(localities) in (1, 2) and not MULTI_TEXT.search(text):
        return out("site", "new_facility_in_programme", localities, regions, from_document)
    if asset and not asset_title and INVESTMENT_PROGRAMME.search(text[:600]):
        asset = None
    multi = (MULTI_TITLE.search(title) or MULTI_TEXT.search(text)
             or len(localities) > MAX_SITE_LOCALITIES)
    linear = LINEAR.search(title) and not asset_title
    placed = bool(localities or regions)

    if asset and not multi and not linear:
        if localities or DISTANCE.search(text):
            return out("site", "asset_and_place", localities, regions, from_document)
        if asset_title and regions:
            return out("site", "named_asset_in_region", localities, regions, from_document)
        if (asset_title and len(countries) == 1 and not PLURAL_ASSETS.search(text)
                and len(title.split()) > len(asset_title.group(0).split())):
            return out("site", "named_asset_only", flag=True)
    if placed:
        programme = MULTI_TITLE.search(title) or MULTI_TEXT.search(text) or row.get("is_framework")
        line = LINE_ASSET.search(title) or LINE_ASSET.search(text)
        vehicles = (is_vehicle_purchase(title, text)
                    or re.search(r"\b(?:rolling stock|fleet|new (?:trams|trains))\b", text[:200], re.I))
        if line and not vehicles and not programme and not NETWORK.search(title):
            return out("named_asset", "line_in_named_places", localities, regions, from_document)
        if COUNTED_SITES.search(title + "\n" + text) and not row.get("is_framework") \
                and not re.search(r"\b(?:RDI|R&D)\b", title):
            return out("named_asset", "counted_sites", localities, regions, from_document)
        basis = ("programme_in_area" if multi else "linear_in_area" if linear
                 else "place_without_single_asset")
        return out("town_region", basis, localities, regions, from_document)
    if not text:
        return out("national", "no_descriptive_text", flag=True)
    asset = asset or ASSET_TEXT.search(operation_text(row, with_impact=True))
    if asset and not multi and not linear and len(countries) == 1:
        # A single asset whose place is absent from the gazetteer or not stated.
        return out("national", "asset_without_place", flag=True)
    return out("national", "multi_country" if len(countries) > 1 else "no_place_identified")


def assign_tiers(ops: pd.DataFrame, cues: dict[str, str] | None = None) -> pd.DataFrame:
    """Return ``ops`` with the locatability columns added (one row per input row).

    ``cues`` maps project_id to the location cues extracted from its documents.
    """
    cues = cues or {}
    rows = []
    for r in ops.to_dict("records"):
        tags = tier_operation(r, cues.get(_clean(r.get("project_id")), ""))
        tags["investment_type"] = investment_type(r, tags["locatability_tier"])
        rows.append(tags)
    tags = pd.DataFrame(
        rows,
        index=ops.index,
        columns=["locatability_tier", "tier_basis", "asset_term", "place_candidates", "n_localities", "tier_review",
                 "investment_type"])
    return pd.concat([ops.drop(columns=tags.columns, errors="ignore"), tags], axis=1)
