"""Stage 7 — financing channel: direct versus intermediated operations.

An operation is marked as intermediated when EIB funds reach final beneficiaries
through a financial intermediary (credit lines, multi-beneficiary intermediated
loans, risk-sharing and securitisation, participations in funds). The final
beneficiary and the investment site of such operations are not published, so they can be
located at most to the area served by the intermediary. All other operations are marked as direct.

The classification is rule-based and deterministic. Each operation is marked with the
rule that determined the outcome (``channel_basis``), and operations on which the
evidence is weak or contradictory are marked for manual review (``channel_review``).

Rules, in order of precedence
    sector       portal sector is "Credit lines"                       intermediated
    title        title names an intermediated product or an SME loan   intermediated
    text         description names an intermediation mechanism, or
                 names SMEs or final beneficiaries and the promoter
                 is a financial institution                            intermediated, review
                                                                       if promoter is not financial
    promoter     promoter, or an institution named in the title, is a
                 bank, lessor or fund manager                          intermediated, review
                 (direct, review, where the title names a physical asset)
    text_ambiguous  description names SMEs or final beneficiaries and
                 the promoter is not a financial institution           direct, review
    default      no evidence of intermediation                         direct

"Direct" under the default rule records the absence of evidence of intermediation.
Where the record has no descriptive text the absence is uninformative, and the
operation is marked for review with basis ``default_no_text``.

A framework loan to a public authority is direct lending: the promoter is the
authority and no financial intermediary is involved. It funds many schemes, which is
a property of its location rather than of its channel. Such operations are marked in
``is_framework`` so that they can be analysed or excluded separately. The EIB likewise
offers framework loans as a public-sector product distinct from intermediated loans. The mandate suffixes "(EGFF)", "(IEU ...)" and "(EDP)" are likewise
not evidence of intermediation, as the mandates cover both direct and intermediated
operations.

Climate and sector tags are not derived here.
"""
from __future__ import annotations

import re

import pandas as pd

from .fetch_pages import promoter_from_page

TEXT_FIELDS = ("description", "objectives", "technical_description", "environmental_aspects")

TITLE_INTERMEDIATED = re.compile(
    r"\b(?:M\.?B\.?I\.?L|GLOBAL LOANS?|CREDIT LINES?|RISK[- ]SHARING|LRS|"
    r"SECURITI[SZ]ATION|ABS|FUND OF FUNDS|(?:EQUITY|VENTURE|CAPITAL|INFRASTRUCTURE|"
    r"INVESTMENT|DEBT|GROWTH|CLIMATE|ENERGY) (?:FUND|PARTNERS)|"
    r"(?:LOANS?|LINES?|FINANCING|FACILITY|SUPPORT|PROGRAMME) (?:FOR|TO) "
    r"(?:\w+ ){0,2}(?:SMES?|MID-? ?CAPS?)|"
    r"(?:SMES?|MID-? ?CAPS?)(?: ?(?:&|AND|/) ?\w+(?:-\w+)?)* "
    r"(?:LOANS?|LINES?|FACILITY|GUARANTEES?|MBIL)|"
    r"SMES?(?: ?(?:&|AND|/) ?MID-? ?CAPS?))\b", re.I)

# Terms that name an intermediation mechanism.
TEXT_INTERMEDIATED = re.compile(
    r"(?:\bfinancial intermediar(?:y|ies)|\bintermediated (?:loan|operation|lending|financing)|"
    r"\bon-?lend(?:ing)?\b|\bon-?lent\b|\b(?:credit line|line of credit|global loan)\b|"
    r"\b(?:partner|intermediary|participating) banks?\b|"
    r"\brisk[- ]sharing\b|\bportfolio guarantee|\bsecuriti[sz]ation\b|"
    r"\b(?:equity|debt|investment|infrastructure|venture capital|energy|credit) fund\b|"
    r"\bfund (?:investing|focus(?:ing|ed)|providing|targeting|financing|dedicated)\b|"
    r"\brisk participation\b|"
    r"\bframework (?:loan|facility) (?:with|to) (?:an? |the )?(?:\w+ ){0,2}?"
    r"(?:bank|banco|banca|landesbank|cr[eé]dit agricole)\b)", re.I)

# Terms that accompany intermediation but also occur in direct operations (a loan to a
# mid-cap company, a regional framework loan with municipal beneficiaries).
TEXT_AMBIGUOUS = re.compile(
    r"(?:\bfinal beneficiar(?:y|ies)|"
    r"\b(?:loans?|financing|finance|funding|lending)\b[^.]{0,60}\b(?:to|for|of)\b[^.]{0,60}"
    r"\b(?:SMEs?|small and medium[- ]sized|mid-?caps?)\b)", re.I)

PROMOTER_FINANCIAL = re.compile(
    r"\b(?:banks?|banka|banco|banca|banque|banques|bankas|caixa\w*|caja|cassa|cr[eé]dit|"
    r"credito|cr[eé]dito|sparkasse\w*|landesbank\w*|(?!broadbank)\w+bank|leasing|leasys|factoring|"
    r"capital partners|asset management|fund|fonds|sgr|unicredit|bpce|bnp|erste group|kfw|"
    r"soci[eé]t[eé] g[eé]n[eé]rale|intesa sanpaolo|santander|bbva)\b", re.I)

# Names containing a banking term without a lending function: banking foundations, export
# credit insurers acting as guarantor, and references to the EIB as "the Bank".
_NOT_LENDER = re.compile(r"\bfundaci[oó]n bancaria [^,;]*|\bseguros de cr[eé]dito\b|\bthe Bank\b", re.I)

# A public authority named first is the promoter, whatever institution it acts through.
PUBLIC_ENTITY = re.compile(
    r"\s*(?:the )?(?:(?:hellenic |slovak |czech )?republic|kingdom|free state|ministry|"
    r"minist[eè]re|ministerio|ministero|r[eé]gion\w*|land|city|municipality|comune|"
    r"province|provincia|federal)\b", re.I)

# Direct operations financing many schemes of one promoter (framework and programme
# loans, co-financing of EU funds).
FRAMEWORK = re.compile(
    r"\b(?:framework loan|programme loan|multi-?scheme|multi-?sector(?:al)?|multi-?component|"
    r"structural programme|(?:investment|municipal|eligible|priority|various) schemes|"
    r"co-?financing (?:of )?(?:the )?(?:eu|european|structural|priority)|"
    r"(?:small|medium)[- ]?(?:sized |size |scale )?(?:municipal |investment |public )*(?:schemes|investments))\b", re.I)
FRAMEWORK_TITLE = re.compile(r"\b(?:FL|FRAMEWORK|CO-?FINANCING|SPL)\b", re.I)

# A single physical asset in the title. A bank or fund named as promoter is then usually
# an investor in, or lender to, the project company rather than an intermediary.
PHYSICAL_TITLE = re.compile(
    r"\b(?:HOSPITAL|AIRPORTS?|INTERCONNECTOR|MOTORWAYS?|ROADS|WIND ?(?:FARM|PARK)|OFFSHORE WIND|"
    r"PLANT|PORT|TUNNEL|METRO|TRAM|RAIL(?:WAY)?|BRIDGE|CAMPUS)\b", re.I)

# Institution names in titles. Narrower than the promoter pattern: compounds in "-bank"
# also name places (Sandbank, Riverbank), and "Cassa" in older titles denotes the Cassa
# per il Mezzogiorno, a public development agency whose operations are direct.
TITLE_FINANCIAL = re.compile(
    r"\b(?:BANK|BANCO|BANCA|BANQUE|\w*SPARKASSEN?|LANDESBANK|LEASING|FUND|UNICREDIT|"
    r"COMMERZBANK|RABOBANK|SWEDBANK|LUMINOR|KFW|BNP PARIBAS|BPCE|CREDIT AGRICOLE|"
    r"SOCIETE GENERALE|INTESA SANPAOLO|SANTANDER|BBVA|SABADELL|CAIXABANK|BANKIA|BARCLAYS|HSBC|NATIXIS|DEXIA|RBS|LLOYDS|CEPAC)\b", re.I)
_TITLE_NOT_FINANCIAL = re.compile(r"\b(?:LEFT|RIGHT|SOUTH|NORTH|EAST|WEST|RIVER|SAND) BANK\b|"
                                  r"\bBANK PROTECTION\b|\b(?:EU|COHESION|STRUCTURAL|REGIONAL) FUND\b", re.I)


def _clean(value) -> str:
    return "" if value is None or pd.isna(value) else str(value).strip()


def promoter(row) -> str:
    """Promoter of an operation, read from the page text where a summary sheet exists.

    Panels collected before December 2026 hold the project name in the promoter column
    where its spelling differs from the list title; the page text takes precedence.
    """
    return promoter_from_page(row.get("description_full")) or _clean(row.get("promoter"))


def operation_text(row, with_impact: bool = False) -> str:
    """Descriptive text of an operation: portal description and page sections.

    The full page text (``description_full``) is used only where no section was parsed
    (legacy pages), and only from the "Description" heading onward, since the remainder
    of the page holds the promoter, navigation and amounts.
    """
    parts = list(dict.fromkeys(t for t in (_clean(row.get(f)) for f in TEXT_FIELDS) if t))
    if not any(_clean(row.get(f)) for f in TEXT_FIELDS[1:]):
        m = re.search(r"\b(?:Description|Objectives)\b(.*)", _clean(row.get("description_full")), re.S)
        if m and m.group(1).strip():
            parts.append(m.group(1).strip())
    text = "\n".join(parts)
    # "Additionality and Impact" is an appraisal statement on EIB policy objectives and
    # financing terms; it is excluded because it names funds and policy areas in general.
    if with_impact:
        return text.strip()
    return re.split(r"\bAdditionality and Impact\b", text, maxsplit=1)[0].strip()


def classify_operation(row) -> dict:
    """Financing channel of one operation, with the determining rule and evidence."""
    title, text = _clean(row.get("title")), operation_text(row)
    sector = _clean(row.get("sector"))
    # The entity comes first; contact details and background may follow it.
    # "SPECIAL PURPOSE ENTITY(IES)/FUND" is a standard entry for project companies.
    entity = promoter(row).replace("SPECIAL PURPOSE ENTITY(IES)/FUND", "").strip("; ,")[:160]

    in_title = TITLE_INTERMEDIATED.search(title)
    in_text = TEXT_INTERMEDIATED.search(text)
    ambiguous = TEXT_AMBIGUOUS.search(text)
    # Older pages publish no promoter; the title often names the institution instead.
    in_promoter = (None if PUBLIC_ENTITY.match(entity)
                   else PROMOTER_FINANCIAL.search(_NOT_LENDER.sub(" ", entity)))
    if not in_promoter and not _TITLE_NOT_FINANCIAL.search(title):
        in_promoter = TITLE_FINANCIAL.search(title)

    framework = bool(FRAMEWORK_TITLE.search(title) or FRAMEWORK.search(text))

    def out(channel, basis, evidence="", review=False):
        return {"finance_channel": channel, "channel_basis": basis,
                "channel_evidence": evidence, "channel_review": review,
                "is_framework": framework and channel == "direct"}

    if re.search(r"\bcredit lines?\b", sector, re.I):
        return out("intermediated", "sector", sector)
    if in_title:
        return out("intermediated", "title", in_title.group(0))
    if in_text or (ambiguous and in_promoter):
        return out("intermediated", "text", (in_text or ambiguous).group(0), review=not in_promoter)
    if in_promoter and PHYSICAL_TITLE.search(title):
        return out("direct", "financial_promoter_named_asset", in_promoter.group(0), review=True)
    if in_promoter:
        return out("intermediated", "promoter", in_promoter.group(0), review=True)
    if ambiguous:
        return out("direct", "text_ambiguous", ambiguous.group(0), review=True)
    if not text:
        return out("direct", "default_no_text", review=True)
    return out("direct", "default")


def classify_channel(ops: pd.DataFrame) -> pd.DataFrame:
    """Return ``ops`` with the financing-channel columns added (one row per input row)."""
    tags = pd.DataFrame([classify_operation(r) for r in ops.to_dict("records")], index=ops.index,
                        columns=["finance_channel", "channel_basis",
                                 "channel_evidence", "channel_review", "is_framework"])
    return pd.concat([ops.drop(columns=tags.columns, errors="ignore"), tags], axis=1)
