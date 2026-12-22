"""Geocoding tests (offline; synthetic NUTS boundaries)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eibscraper.geocode import Nuts, geocode_operation, km   # noqa: E402


@pytest.fixture(scope="module")
def nuts(tmp_path_factory):
    def box(code, name, west, south, east, north):
        ring = [[west, south], [east, south], [east, north], [west, north], [west, south]]
        return {"type": "Feature", "properties": {"NUTS_ID": code, "NAME_LATN": name},
                "geometry": {"type": "Polygon", "coordinates": [ring]}}
    path = tmp_path_factory.mktemp("nuts") / "nuts.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": [
        box("SE232", "Västra Götalands län", 10.5, 57, 15, 60), box("UKX01", "West", -6, 50, -1, 56),
        box("UKX02", "East", -1, 50, 2, 56), box("FR101", "Paris", 1, 48, 3, 49.5),
        box("DK011", "Byen København", 12, 55, 13, 56)]}), encoding="utf-8")
    return Nuts(path)


def _op(title, country, places, n, tier="site"):
    return {"title": title, "country": country, "place_candidates": places, "n_localities": n,
            "locatability_tier": tier}


def test_distance():
    assert km((48.8566, 2.3522), (51.5074, -0.1278)) == pytest.approx(344, abs=2)


def test_most_specific_place_of_a_site_is_primary(nuts):
    recs = geocode_operation(_op("VOLVO SAFETY CENTRE", "Sweden", "Torslanda; Gothenburg", 2), nuts)
    assert [r["place"] for r in recs if r["is_primary"]] == ["Torslanda"]
    assert recs[0]["nuts3"] == "SE232" and recs[0]["geo_precision"] == "locality"


def test_airport_is_located_as_an_asset(nuts):
    rec, = geocode_operation(_op("CPH AIRPORT EXPANSION II", "Denmark", "Copenhagen", 1), nuts)
    assert (rec["geo_precision"], rec["geo_source_id"]) == ("asset", "CPH")
    rec, = geocode_operation(_op("AIRPORT RAIL LINK", "Denmark", "Copenhagen", 1), nuts)
    assert rec["geo_precision"] == "locality"


def test_regions_and_unknown_places(nuts):
    assert geocode_operation(_op("ROADS", "Sweden", "Skåne", 0, "town_region"), nuts) == []
    rec, = geocode_operation(_op("PLANT", "Denmark", "Nr Vium", 1), nuts)
    assert rec["geo_precision"] == "unmatched" and rec["geo_review"] and rec["lat"] is None


def test_all_places_of_a_line_are_kept(nuts):
    recs = geocode_operation(_op("LINE", "United Kingdom", "London; Birmingham", 2, "named_asset"), nuts)
    assert len(recs) == 2 and all(r["geo_precision"] == "locality" for r in recs)


def test_boundary_is_marked_uncertain(nuts):
    assert nuts.find(53, -1.01, "GB")[2] and not nuts.find(53, -3, "GB")[2]
