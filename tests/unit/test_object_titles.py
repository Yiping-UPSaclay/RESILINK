"""Titles people can read (objects.data) and a knowledge store that waits its turn."""

from __future__ import annotations

import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import duckdb
import geopandas as gpd
import pandas as pd
import pytest
from pydantic import BaseModel
from shapely.geometry import Point, box

from resilink.knowledge import store as store_mod
from resilink.knowledge.store import KnowledgeStore
from resilink.objects import load_ontology
from resilink.objects.data import _commune_of, _kept, _titles


class _Empty(BaseModel):
    pass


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
    areas = gpd.GeoDataFrame({"level": ["commune", "commune", "departement"], "name": ["A", "B", "D"], "code": ["01", "02", "9"]},
                             geometry=[box(0, 0, 1, 1), box(1, 0, 2, 1), box(0, 0, 2, 1)], crs=2154)
    pts = gpd.GeoSeries([Point(1.5, 0.5), Point(9, 9), Point(0.5, 0.5)], index=[7, 3, 5], crs=2154)
    got = _commune_of(pts, areas)
    assert got.index.tolist() == [7, 3, 5] and got.loc[7].tolist() == ["B", "02"] and got.loc[5].tolist() == ["A", "01"]
    assert got.loc[3].isna().all()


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


def test_calls_at_the_same_moment_all_get_recorded(tmp_path):
    path = tmp_path / "k.duckdb"

    def one(i: int) -> str:
        return KnowledgeStore(path).record_call("op", _Empty(), _Empty(), "human:test", None)

    with ThreadPoolExecutor(12) as pool:
        ids = list(pool.map(one, range(120)))
    assert len(set(ids)) == 120 and all(KnowledgeStore(path).get_call(i) for i in ids[::20])
    assert not store_mod._OPEN, "nothing stays open: other processes get their turn"


def test_a_table_asked_for_twice_at_once_is_built_once():
    built = []

    @_kept(maxsize=4)
    def build(key: str) -> str:
        built.append(key)
        time.sleep(0.05)
        return key.upper()

    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(build, ["a"] * 8)) == ["A"] * 8
    assert built == ["a"]


def test_a_release_without_a_table_has_no_object_of_that_kind(tmp_path):
    from resilink.io.release import publish_release
    from resilink.objects.data import frame
    from resilink.synthetic import ensure_synthetic_release

    nodes = ensure_synthetic_release().read("nodes")
    publish_release("bare-2026.12.0", {"nodes": (nodes, "internal")}, territory={"id": "bare"}, qa={"status": "pass"},
                    root=tmp_path)
    for kind in ("commune", "line", "hazard_scenario"):
        assert len(frame(load_ontology().type(kind), "bare-2026.12.0", tmp_path)) == 0
