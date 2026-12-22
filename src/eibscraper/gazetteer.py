"""Offline gazetteer of regions and populated places, by country of the EU scope.

Regions are read from ``config/gazetteer_regions.tsv``: NUTS 2021 names at levels 1 to
3 (Eurostat GISCO, (c) EuroGeographics), first-level administrative names and, for
Ireland and the United Kingdom, counties (GeoNames, CC BY 4.0), and a short list of
English exonyms. Populated places are read from the GeoNames extract distributed with
the ``geonamescache`` package (CC BY 4.0).

A lookup is restricted to the countries recorded for the operation, so that a name
shared across countries is not matched outside them. Matching is on names only; no
coordinates are assigned at this stage.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import pandas as pd

from . import scope

REGIONS_TSV = Path(__file__).resolve().parents[2] / "config" / "gazetteer_regions.tsv"
MIN_POPULATION = 1000            # places admitted for matching in running text
MIN_POPULATION_TITLE = 5000      # titles are upper case, so capitalisation gives no signal
MIN_POPULATION_ALTERNATES = 50000   # alternate spellings admitted for larger places only
MAX_WORDS = 5

ISO2 = {
    "Austria": "AT", "Belgium": "BE", "Bulgaria": "BG", "Croatia": "HR", "Cyprus": "CY",
    "Czechia": "CZ", "Denmark": "DK", "Estonia": "EE", "Finland": "FI", "France": "FR",
    "Germany": "DE", "Greece": "GR", "Hungary": "HU", "Ireland": "IE", "Italy": "IT",
    "Latvia": "LV", "Lithuania": "LT", "Luxembourg": "LU", "Malta": "MT", "Poland": "PL",
    "Portugal": "PT", "Romania": "RO", "Slovakia": "SK", "Slovenia": "SI", "Spain": "ES",
    "Sweden": "SE", "The Netherlands": "NL", "United Kingdom": "GB",
}

# Place names that coincide with ordinary words in operation titles or descriptions.
STOPWORDS = set("""
    bank banks energy green water park parks centre center central port ports force union
    most bad plan loan loans research march hall reading rail road roads power solar wind
    grid project projects programme framework city town region regional national urban
    housing health hospital school university college campus airport station bridge tunnel
    line lines network north south east west northern southern eastern western nord sud
    mobile data transport line invest investment europe european europa phase part section
    section environmental social financing finance company group holding public private
    works sewage waste district services service system systems industry digital sustainable
    rain adria circoscrizione centro centrale provence porto puerto ponte campo villa castello
    save street tram metro smart climate infrastructure development renewal extension
    upgrade modernisation renewable innovation production plant plants bus fleet gas oil
    electricity distribution transmission storage battery heat heating offshore onshore
    along same from with this that they these about over under both such sale sales
    large long broad fine first five four nine ideal image main media mira norma opera
    orange order person plus prime rest role sole star talent target term this total
    union unit value vital wave when where while will zero general portal change store grad
    banca stock ceska zagrebacka ville quarto mitte vinci marco""".split())


def fold(name: str) -> str:
    """Case-, accent- and punctuation-insensitive key for a name."""
    s = str(name).replace("ł", "l").replace("Ł", "L").replace("ß", "ss").replace("ø", "o").replace("Ø", "O")
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).casefold()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


# Includes endonyms, which NUTS lists at levels 1-2 for the smaller member states.
COUNTRY_KEYS = ({fold(c) for c in scope.EU_SCOPE} | {"netherlands", "great britain", "czech republic"}
                | set("""danmark eesti eire espana france hrvatska italia kypros latvija lietuva
                    magyarorszag nederland osterreich polska portugal romania slovenija slovensko
                    suomi sverige""".split()))


def _usable(key: str, country: str = "") -> bool:
    if (key, country) == ("porto", "Portugal"):   # "porto" is a common noun in Italian only
        return True
    return len(key) >= 4 and key not in STOPWORDS and key not in COUNTRY_KEYS and not key.isdigit()


@lru_cache(maxsize=1)
def _regions() -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for r in pd.read_csv(REGIONS_TSV, sep="\t", keep_default_na=False).itertuples():
        key = fold(r.region)
        if _usable(key):
            out.setdefault(r.country, {})[key] = r.region
    return out


@lru_cache(maxsize=1)
def _places() -> dict[str, dict[str, tuple[str, int]]]:
    """{country: {key: (name, population)}}; the most populous bearer of a key is kept.

    An alternate spelling that is also a region name is left to the region, so that, for
    example, "Brandenburg" is not read as the town of Brandenburg an der Havel.
    """
    import geonamescache

    country = {v: k for k, v in ISO2.items()}
    cities = geonamescache.GeonamesCache(min_city_population=MIN_POPULATION).get_cities().values()
    out: dict[str, dict[str, tuple[str, int]]] = {c: {} for c in ISO2}
    for c in cities:
        label = country.get(c["countrycode"])
        pop = int(c["population"] or 0)
        if label is None or pop < MIN_POPULATION:
            continue
        if re.search(r"circoi?scrizione|arrondissement|municipio", c["name"], re.I):
            continue   # city districts, numbered like the phases of an operation
        names = [c["name"]]
        if pop >= MIN_POPULATION_ALTERNATES:
            # Codes (e.g. "MUC") and lower-case transliterations are excluded.
            names += [a for a in c["alternatenames"] if len(a) >= 5 and a[0].isupper() and not a.isupper()]
        for i, n in enumerate(names):
            key = fold(n)
            if not _usable(key, label) or (i and key in _regions().get(label, {})):
                continue
            held = out[label].get(key)
            if held is None or pop > held[1]:
                out[label][key] = (c["name"], pop)
    return out


_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.U)


def is_locality(name: str, countries) -> bool:
    """Whether ``name`` is also a town in one of ``countries``."""
    return any(fold(name) in _places().get(c, {}) for c in countries)


def find_places(text: str, countries, is_title: bool = False) -> dict[str, list[str]]:
    """Region and locality names of the given countries found in ``text``.

    The longest name starting at each word is taken. In running text the first and last
    word of a candidate must be capitalised. A name that denotes both a region and a
    locality (e.g. a city that is its own NUTS 3 region) is returned as a locality.
    """
    labels = [c for c in (scope.canonical(x) for x in countries) if c in ISO2]
    found = {"localities": [], "regions": []}
    if not labels or not text:
        return found
    regions, places = _regions(), _places()
    floor = MIN_POPULATION_TITLE if is_title else MIN_POPULATION
    words = list(_WORD.finditer(text))
    i = 0
    while i < len(words):
        step = 1
        if is_title or words[i].group(0)[0].isupper():
            for n in range(min(MAX_WORDS, len(words) - i), 0, -1):
                first, last = words[i], words[i + n - 1]
                span = text[first.start():last.end()]
                if re.search(r"[.;:\n()]", span) or not (is_title or last.group(0)[0].isupper()):
                    continue
                key = fold(span)
                hit = kind = None
                for c in labels:
                    place = places[c].get(key)
                    if place and place[1] >= floor:
                        hit, kind = place[0], "localities"
                        break
                    if key in regions.get(c, {}):
                        hit, kind = regions[c][key], "regions"
                if hit:
                    if hit not in found[kind]:
                        found[kind].append(hit)
                    step = n
                    break
        i += step
    return found
