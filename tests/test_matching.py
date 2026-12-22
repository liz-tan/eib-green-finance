"""Operation matching: near-identical sibling names and out-of-scope CAS operations."""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eibscraper import cas_append, recover_missing          # noqa: E402
from eibscraper.cas_append import _is_sibling, _norm        # noqa: E402

A3 = "ROMANIA A3 MOTORWAY - RRF CO-FINANCING"
A7 = "ROMANIA A7 MOTORWAY - RRF CO-FINANCING"


def _bench(rows):
    b = pd.DataFrame(rows, columns=["year", "country", "operation_name", "amount_eurm"])
    for c in ["caes_pct", "climate_action_pct", "env_sust_pct", "caes_eurm",
              "climate_action_eurm", "env_sust_eurm"] + cas_append.CLIMATE_EURM:
        b[c] = 1.0
    b["name_key"] = b["operation_name"].map(_norm)
    return b


def _panel(tmp_path, rows):
    f = tmp_path / "panel.csv"
    pd.DataFrame(rows, columns=["project_id", "title", "signature_date"]).to_csv(f, index=False)
    return str(f)


def test_is_sibling():
    a3, a7 = _norm(A3), _norm(A7)
    assert _is_sibling(a3, a7, {a7}, {a3, a7})
    assert not _is_sibling(a3, a3, {a3}, {a3})
    # A renamed operation has no exact counterpart in the other source.
    dws, deutsche = "DWSFUNDII", "DEUTSCHEFUNDII"
    assert not _is_sibling(dws, deutsche, {dws}, {deutsche})


def test_missing_operation_not_hidden_by_sibling(tmp_path):
    ids = tmp_path / "ids.csv"
    pd.DataFrame({"project_id": ["1", "2"], "title": [A7, "BANCO  EXEMPLO LOAN FOR SMES IX"],
                  "signature_date": ["2023-06-14", "2020-05-01"]}).to_csv(ids, index=False)
    spine = pd.DataFrame({"name": [A3, A7, "BANCO EXEMPLO LOAN FOR SME IX"],
                          "sig_year": [2023, 2023, 2020], "country": ["Romania"] * 2 + ["Spain"],
                          "signature_date": ["20/11/2023", "14/06/2023", "01/05/2020"],
                          "signed_eur": [2e8, 6e8, 1e8]})
    miss = recover_missing.missing_operations(spine, ids)
    assert list(miss["operation"]) == [A3]        # the respelt third name still matches


def test_resolve_id_rejects_sibling():
    class Fetcher:
        def get_json(self, url):
            return {"data": [{"id": 20220839, "title": A7}]}
    keys = {_norm(A3), _norm(A7)}
    assert recover_missing.resolve_id(Fetcher(), A3, export_keys=keys) is None
    assert recover_missing.resolve_id(Fetcher(), A7, export_keys=keys)["project_id"] == "20220839"


def test_completeness_reports_missing_sibling(tmp_path):
    panel = _panel(tmp_path, [["20220839", A7, "2023-06-14"]])
    bench = _bench([[2023, "Romania", A3, 200], [2023, "Romania", A7, 600]])
    assert cas_append.completeness_check(panel, bench, "EU") == [(2023, A3)]


def test_out_of_scope_cas_operation_not_matched(tmp_path):
    panel = _panel(tmp_path, [["20140674", "CAIXABANK LOAN FOR SMES AND MIDCAPS III", "2015-05-05"],
                              ["20160529", "DWS PAN-EUROPEAN INFRASTRUCTURE FUND II", "2017-05-04"]])
    bench = _bench([[2016, "Turkey", "AKBANK LOAN FOR SMES AND MIDCAPS III", 195.24],
                    [2017, "Regional - EU countries",
                     "DEUTSCHE PAN- EUROPEAN INFRASTRUCTURE FUND II", 100.7]])
    out = cas_append.match_panel(panel, bench).set_index("project_id")["cas_matched"]
    assert not out[20140674]
    assert out[20160529]
