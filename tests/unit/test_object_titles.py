"""Titles people can read (objects.data) and a knowledge store that waits its turn."""

from __future__ import annotations

import subprocess
import sys

import duckdb
import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Point, box

from resilink.knowledge import store as store_mod
from resilink.knowledge.store import KnowledgeStore
from resilink.objects import load_ontology
from resilink.objects.data import _commune_of, _titles


def test_titles_use_the_name_then_the_class_and_commune_then_the_key():
    df = pd.DataFrame({"id": ["a", "b", "c", "d", "e", "f"],
                       "name": ["CASTELLET (LE)", "13004_055", None, "", None, "T\u00eate"],
                       "class": ["sub_tx", "mobile_site", "sub_mv_lv", "sub_mv_lv", None, "sub_tx"],
                       "commune": ["Arles", "Arles", "Arles", None, None, None],
                       "operator": ["RTE", "Free Mobile", "Enedis", "Enedis", None, None]})
    assert _titles(df, load_ontology().type("asset")).tolist() == [
        "CASTELLET (LE)", "Mobile site 13004_055", "MV/LV substation, Arles", "MV/LV substation", "e", "T\u00eate"]


def test_an_operator_given_as_the_name_is_not_a_title():
    df = pd.DataFrame({"id": ["x"], "name": ["Orange"], "operator": ["Orange"], "class": ["exchange"], "commune": ["Arles"]})
    assert _titles(df, load_ontology().type("asset")).tolist() == ["Telecom exchange, Arles"]


def test_each_point_gets_its_commune_and_none_at_sea():
    areas = gpd.GeoDataFrame({"level": ["commune", "commune", "departement"], "name": ["A", "B", "D"]},
                             geometry=[box(0, 0, 1, 1), box(1, 0, 2, 1), box(0, 0, 2, 1)], crs=2154)
    pts = gpd.GeoSeries([Point(1.5, 0.5), Point(9, 9), Point(0.5, 0.5)], index=[7, 3, 5], crs=2154)
    got = _commune_of(pts, areas)
    assert got.index.tolist() == [7, 3, 5] and got[7] == "B" and got[5] == "A" and pd.isna(got[3])


def test_the_store_waits_for_a_busy_file_then_gives_up(tmp_path, monkeypatch):
    real, calls = duckdb.connect, []

    def busy_twice(path):
        calls.append(path)
        if len(calls) < 3:
            raise duckdb.IOException("The process cannot access the file")
        return real(path)

    monkeypatch.setattr(store_mod.duckdb, "connect", busy_twice)
    store_mod._connect(tmp_path / "k.duckdb", first_wait_s=0.001).close()
    assert len(calls) == 3

    def always_busy(path):
        raise duckdb.IOException("The process cannot access the file")

    monkeypatch.setattr(store_mod.duckdb, "connect", always_busy)
    with pytest.raises(duckdb.IOException):
        store_mod._connect(tmp_path / "k.duckdb", attempts=3, first_wait_s=0.001)


def test_the_store_opens_once_another_process_lets_go(tmp_path):
    path = tmp_path / "k.duckdb"
    KnowledgeStore(path)
    hold = "import duckdb, sys, time; c = duckdb.connect(sys.argv[1]); print('held', flush=True); time.sleep(0.6)"
    other = subprocess.Popen([sys.executable, "-c", hold, str(path)], stdout=subprocess.PIPE)
    assert other.stdout is not None and other.stdout.readline().strip() == b"held"
    try:
        assert len(KnowledgeStore(path).list_proposals()) == 0
    finally:
        other.wait(timeout=30)
        other.stdout.close()
