"""EU collection scope, shared across pipeline stages.

The treatment dataset is scoped to the European Union: the 27 member states, the
United Kingdom (retained for its pre-2020 EIB lending), and the pan-EU
"EU Countries" residual used for operations not attributable to a single member
state. European Investment Bank lending outside this set (EIB Global) is out of
scope.

Country labels follow the list-API and financed-operations-export spelling; known
spelling variants are mapped to a canonical label before membership is tested, so a
single list (``EU_SCOPE``) governs scope for the harvest (``harvest_ids``), the
spine (``apportion``) and the benchmark and QA stages (``cas_append``, ``qa_checks``).
A whole-EU run is selected by setting the configured country to a scope sentinel
(e.g. ``EU``) in place of a single country name.
"""
from __future__ import annotations

EU_MEMBER_STATES = {
    "Austria", "Belgium", "Bulgaria", "Croatia", "Cyprus", "Czechia", "Denmark",
    "Estonia", "Finland", "France", "Germany", "Greece", "Hungary", "Ireland",
    "Italy", "Latvia", "Lithuania", "Luxembourg", "Malta", "Poland", "Portugal",
    "Romania", "Slovakia", "Slovenia", "Spain", "Sweden", "The Netherlands",
}

# Non-member states retained in scope by project decision.
RETAINED_NON_MEMBERS = {"United Kingdom"}

# Pan-EU / multi-country aggregate labels kept in scope.
EU_AGGREGATE_LABELS = {"EU Countries"}

EU_SCOPE = EU_MEMBER_STATES | RETAINED_NON_MEMBERS | EU_AGGREGATE_LABELS

# Spelling variants mapped to the canonical label used in EU_SCOPE.
_ALIASES = {
    "Czech Republic": "Czechia",
    "Netherlands": "The Netherlands",
    "Slovak Republic": "Slovakia",
    "EU countries": "EU Countries",
    # CAS climate action lists label the pan-EU residual "Regional - EU countries".
    "Regional - EU countries": "EU Countries",
    "Regional - EU Countries": "EU Countries",
    "United Kingdom of Great Britain and Northern Ireland": "United Kingdom",
}

# Sentinels that select the whole-EU scope in place of a single country.
_SCOPE_SENTINELS = {"EU", "EU27", "EU-27", "EU WIDE", "EU-WIDE", "EU_WIDE"}


def canonical(label) -> str:
    """Return the canonical country label, mapping known spelling variants."""
    s = str(label).strip()
    return _ALIASES.get(s, s)


def in_scope(label) -> bool:
    """True if a country label falls within the EU collection scope."""
    return canonical(label) in EU_SCOPE


def is_eu_scope(country) -> bool:
    """True if the configured country selects the whole-EU scope rather than one country."""
    return str(country).strip().upper() in _SCOPE_SENTINELS
