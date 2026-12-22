"""Stage 8b — coordinates and NUTS codes for the places named by an operation.

Every locality in ``place_candidates`` (see ``locatability``) is assigned coordinates
offline, so that results are reproducible and no operation details are sent to an
external service. The unit of output is operation x place.

Sources
    GeoNames (``geonamescache``, places of 500 inhabitants or more)   town coordinates
    ``airportsdata``                                                   airport coordinates
    Eurostat GISCO NUTS 2021 level 3 boundaries                        NUTS codes

Precision (``geo_precision``)
    asset       coordinates of the asset itself; airports only
    locality    centre of the named town. For a site this is the town in or near which
                the asset stands, not the asset
    unmatched   the place is named in the text but is absent from GeoNames

``geo_basis`` records how a place was selected: ``only_match`` (one place of that name in
the country), ``region_named`` (the homonym in a region that the text also names),
``near_other_place`` (the homonym nearest to another place of the operation),
``most_populous`` or ``airport_match``. ``geo_review`` marks places for manual review:
homonyms resolved by population alone, sites with places more than ``CLUSTER_KM`` apart,
places absent from the source, and places close to a NUTS 3 boundary.

A site is a single point. Where the text gives several nearby places, the least populous
is taken as the most specific ("Torslanda (Gothenburg)") and marked ``is_primary``. All
places of a named asset are retained, as they are the ends or stops of a line, or
separate sites; the course of a line is not reconstructed.

Regions named without a town are listed with their operation in ``place_candidates`` and
are not assigned coordinates here. A place named in a description need not be the
investment site (Ebeling), so accuracy is to be established on a hand-checked sample.
"""
from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path

import pandas as pd

from .classify import _clean
from .gazetteer import ISO2, fold
from .locatability import operation_countries

NUTS_URL = ("https://gisco-services.ec.europa.eu/distribution/v2/nuts/geojson/"
            "NUTS_RG_01M_2021_4326_LEVL_3.geojson")
NUTS_FILE = Path("data/external/NUTS_RG_01M_2021_4326_LEVL_3.geojson")

CLUSTER_KM = 50             # places further apart are not taken as one site
NEAR_KM = 75                # maximum distance at which another place settles a homonym
AIRPORT_KM = 60             # maximum distance from the named town to its airport
RIVAL_SHARE = 0.05          # a homonym with this share of the population is a rival
BOUNDARY_KM = 2             # NUTS 3 code uncertain within this distance of a boundary
COAST_KM = 10               # maximum distance outside the generalised boundaries

AIRPORT_TSV = Path(__file__).resolve().parents[2] / "config" / "airports_by_city.tsv"
# French overseas regions have their own ISO codes in GeoNames.
OVERSEAS = {"FR": ["FR", "RE", "GP", "MQ", "GF", "YT"]}

# Singular only: a title naming "airports" denotes an operator with several sites.
AIRPORT = re.compile(r"\b(?:airport|a[eé]roport|a[eé]rogare|flughafen|aeropuerto|aeroporto|"
                     r"lufthavn|flygplats|lentoasema)\b", re.I)
AIRPORT_LINK = re.compile(r"\b(?:rail\w*|express|metro|autobahn\w*|motorway|road|link)\b", re.I)
COLUMNS = ["place", "place_order", "is_primary", "geo_name", "lat", "lon", "nuts3", "nuts3_name",
           "geo_precision", "geo_basis", "geo_source", "geo_source_id", "geo_review", "geo_note"]


def km(a, b) -> float:
    """Great-circle distance between two (lat, lon) pairs."""
    la, lo, lb, lp = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lb - la) / 2) ** 2 + math.cos(la) * math.cos(lb) * math.sin((lp - lo) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


# --------------------------------------------------------------------- sources
@lru_cache(maxsize=1)
def _towns() -> dict[tuple[str, str], list[dict]]:
    """{(ISO country, name key): places bearing the name}, by descending population."""
    import geonamescache

    wanted = set(ISO2.values()) | set(OVERSEAS["FR"])
    out: dict[tuple[str, str], list[dict]] = {}
    alternates = []
    for c in geonamescache.GeonamesCache(min_city_population=500).get_cities().values():
        if c["countrycode"] in wanted:
            t = {"name": c["name"], "lat": float(c["latitude"]), "lon": float(c["longitude"]),
                 "pop": int(c["population"] or 0), "id": str(c["geonameid"]), "iso": c["countrycode"]}
            out.setdefault((t["iso"], fold(t["name"])), []).append(t)
            alternates += [((t["iso"], fold(a)), t) for a in c["alternatenames"] if len(a) >= 4]
    primary = set(out)
    for key, t in alternates:          # an alternate name is used only where no place bears it
        if key not in primary and all(t["id"] != u["id"] for u in out.get(key, [])):
            out.setdefault(key, []).append(t)
    for towns in out.values():
        towns.sort(key=lambda t: -t["pop"])
    return out


@lru_cache(maxsize=1)
def _airports() -> dict[str, list[dict]]:
    """Airports with an IATA code, by ISO country."""
    import airportsdata

    out: dict[str, list[dict]] = {}
    for a in airportsdata.load("IATA").values():
        out.setdefault(a["country"], []).append(a)
    return out


@lru_cache(maxsize=1)
def _main_airports() -> list[tuple[str, re.Pattern, str]]:
    """Airport of a city with several aerodromes, or named differently in the source."""
    table = pd.read_csv(AIRPORT_TSV, sep="\t", dtype=str)
    return [(ISO2[r.country], re.compile(rf"\b(?:{r.title_pattern})\b", re.I), r.iata) for r in table.itertuples()]


def download_nuts(path: Path = NUTS_FILE) -> Path:
    """Download the NUTS 3 boundaries once."""
    import requests

    if not path.exists():
        print(f"[geocode] downloading NUTS 2021 boundaries -> {path}")
        r = requests.get(NUTS_URL, timeout=120)
        r.raise_for_status()
        r.json()                                 # an error page is not written to disk
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(r.content)
    return path


class Nuts:
    """Point lookup in NUTS 3 boundaries (GeoJSON, longitude/latitude)."""

    def __init__(self, path):
        from shapely import STRtree
        from shapely.geometry import shape

        features = json.loads(Path(path).read_text(encoding="utf-8"))["features"]
        props = [f["properties"] for f in features]
        self.ids = [p.get("NUTS_ID") or p.get("id") for p in props]
        self.names = [p.get("NAME_LATN") or p.get("na") or p.get("NUTS_NAME") for p in props]
        self.shapes = [shape(f["geometry"]) for f in features]
        self.tree = STRtree(self.shapes)

    def find(self, lat: float, lon: float, iso: str = "") -> tuple[str, str, bool]:
        """(code, name, uncertain) of the region containing the point.

        A point outside all regions (coast, small island) takes the nearest one within
        ``COAST_KM``. Only regions of the country ``iso`` are considered where given.
        """
        from shapely.geometry import Point

        prefix = {"GR": "EL", "GB": "UK", **dict.fromkeys(OVERSEAS["FR"], "FR")}.get(iso, iso)
        point, reach = Point(lon, lat), COAST_KM / 111 / max(math.cos(math.radians(lat)), 0.3)
        near = [i for i in self.tree.query(point.buffer(reach)) if self.ids[i].startswith(prefix)]
        if not near:
            return "", "", True
        # Degrees of longitude are scaled so that distances are comparable in both axes.
        best = min(near, key=lambda i: self.shapes[i].distance(point))
        outside = self.shapes[best].distance(point) * 111
        if outside > COAST_KM:
            return "", "", True
        rival = any(self.shapes[i].distance(point) * 111 < BOUNDARY_KM for i in near if i != best)
        return self.ids[best], self.names[best] or "", bool(rival)


# ------------------------------------------------------------------- selection
def _candidates(place: str, isos: list[str]) -> list[dict]:
    key = fold(place)
    return sorted((t for iso in isos for t in _towns().get((iso, key), [])), key=lambda t: -t["pop"])


def _region_keys(regions: list[str]) -> set[str]:
    return {w for r in regions for w in fold(r).split() if len(w) >= 5}


def _select(cands: list[dict], regions: list[str], fixed: list[dict], nuts: Nuts) -> tuple[dict, str, bool]:
    """The place meant among homonyms: (place, basis, review)."""
    if len(cands) == 1:
        return cands[0], "only_match", False
    keys = _region_keys(regions)
    if keys:
        inside = [c for c in cands if keys & set(fold(nuts.find(c["lat"], c["lon"], c["iso"])[1]).split())]
        if inside:
            return inside[0], "region_named", False
    if fixed:
        d = lambda c: min(km((c["lat"], c["lon"]), (f["lat"], f["lon"])) for f in fixed)
        nearest = min(cands, key=d)
        if d(nearest) <= NEAR_KM:
            return nearest, "near_other_place", False
    top = cands[0]
    rival = any(c["pop"] >= RIVAL_SHARE * top["pop"] and km((c["lat"], c["lon"]), (top["lat"], top["lon"])) > 20
                for c in cands[1:])
    return top, "most_populous", rival


def _airport(title: str, isos: list[str], towns: list[dict]) -> dict | None:
    """The airport named in the title, or the only one near the named town."""
    for iso, pattern, iata in _main_airports():
        if iso in isos and pattern.search(title):
            return next(a for v in _airports().values() for a in v if a["iata"] == iata)
    if re.search(r"\bnew\b", title, re.I):
        return None                    # a new airport may not be at the site of the present one
    words = {w for w in fold(AIRPORT.sub(" ", title)).split() if len(w) >= 4}
    near = [a for iso in isos for a in _airports().get(iso, [])
            if any(km((a["lat"], a["lon"]), (t["lat"], t["lon"])) <= AIRPORT_KM for t in towns)]
    named = [a for a in near if words & (set(fold(a["name"]).split()) | set(fold(a["city"]).split()))]
    if len(named) > 1:                 # several airports of one city: the title must name one
        exact = [a for a in named if words & (set(fold(a["name"]).split()) - set(fold(a["city"]).split()))]
        named = exact if len(exact) == 1 else []
        return named[0] if named else None
    if named:
        return named[0]
    return near[0] if len(near) == 1 else None


def geocode_operation(row, nuts: Nuts) -> list[dict]:
    """Coordinates of the localities of one operation, one record per place."""
    places = [p for p in _clean(row.get("place_candidates")).split("; ") if p]
    n = int(row.get("n_localities") or 0)
    localities, regions = places[:n], places[n:]
    tier = row.get("locatability_tier")
    isos = [i for c in operation_countries(row) if c in ISO2 for i in OVERSEAS.get(ISO2[c], [ISO2[c]])]

    found = {p: _candidates(p, isos) for p in localities}
    chosen: dict[str, tuple[dict, str, bool]] = {}
    for p in sorted((p for p in localities if found[p]), key=lambda p: len(found[p])):
        chosen[p] = _select(found[p], regions, [c[0] for c in chosen.values()], nuts)

    out = []
    for order, p in enumerate(localities, 1):
        rec = dict.fromkeys(COLUMNS, "")
        rec.update(place=p, place_order=order, is_primary=False)
        if p not in chosen:
            rec.update(lat=None, lon=None, geo_precision="unmatched", geo_review=True,
                       geo_note="place absent from GeoNames")
        else:
            t, basis, review = chosen[p]
            code, name, uncertain = nuts.find(t["lat"], t["lon"], t["iso"])
            notes = (["homonym resolved by population"] if review else []) + \
                    (["close to a NUTS 3 boundary"] if uncertain else [])
            rec.update(geo_name=t["name"], lat=t["lat"], lon=t["lon"], nuts3=code, nuts3_name=name,
                       geo_precision="locality", geo_basis=basis, geo_source="GeoNames",
                       geo_source_id=t["id"], geo_review=bool(notes), geo_note="; ".join(notes))
        out.append(rec)

    if tier == "site" and chosen:
        towns = [chosen[p][0] for p in localities if p in chosen]
        spread = max(km((a["lat"], a["lon"]), (b["lat"], b["lon"])) for a in towns for b in towns)
        matched = [r for r in out if r["place"] in chosen]
        primary = (min(matched, key=lambda r: chosen[r["place"]][0]["pop"]) if spread <= CLUSTER_KM else matched[0])
        primary["is_primary"] = True
        if spread > CLUSTER_KM:
            primary.update(geo_review=True, geo_note="; ".join(
                filter(None, [primary["geo_note"], "places of the site are far apart"])))
        title = _clean(row.get("title"))
        if AIRPORT.search(title) and not AIRPORT_LINK.search(title):
            a = _airport(title, isos, towns)
            if a:
                code, name, uncertain = nuts.find(a["lat"], a["lon"], a["country"])
                primary.update(geo_name=a["name"], lat=a["lat"], lon=a["lon"], nuts3=code, nuts3_name=name,
                               geo_precision="asset", geo_basis="airport_match", geo_source="airportsdata",
                               geo_source_id=a["iata"], geo_review=uncertain,
                               geo_note="close to a NUTS 3 boundary" if uncertain else "")
    elif tier != "site":
        for r in out:
            r["is_primary"] = r["place_order"] == 1
    return out


def geocode_operations(ops: pd.DataFrame, nuts_path) -> pd.DataFrame:
    """One row per operation x locality, with coordinates and NUTS 3 code."""
    nuts = Nuts(nuts_path)
    keep = [c for c in ("project_id", "title", "country", "finance_channel", "investment_type",
                        "locatability_tier", "asset_term", "cas_matched", "total_signed_eur",
                        "page_link") if c in ops]
    rows = []
    for r in ops.to_dict("records"):
        head = {k: r[k] for k in keep}
        rows += [{**head, **g} for g in geocode_operation(r, nuts)]
    return pd.DataFrame(rows, columns=keep + COLUMNS)
