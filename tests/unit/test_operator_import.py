"""Operator-data readiness (roadmap OPX): a delivered file is snapshotted and drift-gated like open data, staged
through a code-free mapping, and switch states reach the connectivity model only when the experiment asks."""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pytest
import scipy.sparse as sp
from shapely.geometry import LineString, Point, box

from resilink.domain.config import TerritoryConfig
from resilink.etl import staging
from resilink.etl.adapters import generic_mapping as gm
from resilink.etl.contracts import SourceSpec, load_sources
from resilink.etl.snapshot import DriftError, fetch_snapshot
from resilink.io import geoparquet as gpq
from resilink.io.paths import data_root
from resilink.network.compiled import CompiledNetwork
from resilink.service.connectivity import ConnectivityService
from resilink.service.plugin import ConnectivityParams

X0, Y0 = 890_000.0, 6_240_000.0
TERR = TerritoryConfig(id="opx", name="Operator test", selector={"departement": ["13"]}, buffer_m=1000.0,
                       crs_metric="EPSG:2154", grid={"id": "insee200m", "crs": "EPSG:3035", "size_m": 200})
SUBS = SourceSpec(id="opx.test_substations", provider="Operator X", connector="local_file", base_url="file",
                  dataset="opx-test/delivery.gpkg", format="gpkg", layer="postes", licence="Convention test",
                  sensitivity="restricted")
LINES = SUBS.model_copy(update={"id": "opx.test_lines", "layer": "troncons"})
SUBS_MAPPING = """
adapter: generic_mapping
source_id: opx.test_substations
target: {layer: elec, class: sub_primary}
mode: merge
id: {ns: opx, key_field: CODE}
columns:
  name: NOM
  voltage_kv: {field: TENSION, transform: kv_from_label}
  operator: {const: Operator X}
where: {ETAT: [EN SERVICE]}
licence: Convention test
"""
LINES_MAPPING = """
adapter: generic_mapping
source_id: opx.test_lines
target: {layer: elec, class: cable_mv}
mode: replace
id: {ns: opx, key_field: ID}
columns:
  normally_open: {field: POSITION, map: {OUVERT: true, FERME: false}}
licence: Convention test
"""


def write_delivery(drop_field: str | None = None) -> None:
    path = data_root() / "imports" / "opx-test" / "delivery.gpkg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    subs = gpd.GeoDataFrame({
        "CODE": ["P1", "P2", "P2", None, "P 4", "P5", "P6"],
        "NOM": ["Poste 1", "Poste 2", "Poste 2 bis", "Sans code", "Poste 4", "Poste 5", "Loin"],
        "TENSION": ["63 kV", "20000 V", "HTA", "225", "63kV", "x", "63 kV"],
        "ETAT": ["EN SERVICE"] * 5 + ["DEPOSE", "EN SERVICE"],
    }, geometry=[Point(X0 + 100, Y0 + 100), Point(X0 + 200, Y0 + 200), Point(X0 + 210, Y0 + 210),
                 Point(X0 + 300, Y0 + 300), Point(X0 + 2_400, Y0 + 400), Point(X0 + 500, Y0 + 500),
                 Point(X0 + 50_000, Y0)], crs="EPSG:2154")
    if drop_field:
        subs = subs.drop(columns=drop_field)
    subs.to_file(path, layer="postes", driver="GPKG")
    lines = gpd.GeoDataFrame({"ID": ["L1", "L2", "L3"], "POSITION": ["FERME", "OUVERT", "INCONNU"]},
                             geometry=[LineString([(X0, Y0), (X0 + 100, Y0)]), LineString([(X0, Y0 + 50), (X0 + 100, Y0 + 50)]),
                                       LineString([(X0, Y0 + 90), (X0 + 100, Y0 + 90)])], crs="EPSG:2154")
    lines.to_file(path, layer="troncons", driver="GPKG")


@pytest.fixture
def opx(tmp_path, monkeypatch):
    """Delivery file, snapshots, staged territory extent and the two mappings registered."""
    write_delivery()
    monkeypatch.setattr(staging, "load_sources", lambda path="configs/sources.yaml": {
        **load_sources(), SUBS.id: SUBS, LINES.id: LINES})
    out = tmp_path / "staging" / TERR.id
    out.mkdir(parents=True)
    core = box(X0, Y0, X0 + 2_000, Y0 + 2_000)
    gpq.write_canonical(gpd.GeoDataFrame({"extent_id": ["core", "buffer"], "kind": ["core", "buffer"],
                                          "buffer_m": [0.0, 1000.0]}, geometry=[core, core.buffer(1000)],
                                         crs="EPSG:2154"), out / "territory_extent.parquet",
                        table="territory_extent", release_id="staging:opx", schema_version="1.0.0")
    maps = tmp_path / "imports"
    maps.mkdir()
    (maps / "opx_substations.yaml").write_text(SUBS_MAPPING, encoding="utf-8")
    (maps / "opx_lines.yaml").write_text(LINES_MAPPING, encoding="utf-8")
    for spec in (SUBS, LINES):
        fetch_snapshot(spec, TERR, root=tmp_path)
    ids = gm.register_mappings(maps)
    yield tmp_path, ids
    for aid in ids:
        staging.ADAPTERS.pop(aid, None)


def test_mapped_import_is_staged_with_ids_columns_and_qa(opx):
    root, ids = opx
    assert ids == ["import.opx_lines", "import.opx_substations"]
    rec = staging.stage("import.opx_substations", TERR, root=root)[0]
    t = gpq.read_canonical(root / "staging" / TERR.id / "stg_import_opx_substations.parquet")
    assert rec.sensitivity == "restricted" and rec.adapter.startswith("import.opx_substations@1.0.0+")
    assert list(t["rid"]) == ["elec.sub_primary:opx:P1", "elec.sub_primary:opx:P2", "elec.sub_primary:opx:P_4"]
    assert list(t["voltage_kv"]) == [63.0, 20.0, 63.0] and set(t["operator"]) == {"Operator X"}
    assert list(t["in_core"]) == [True, True, False]  # P 4 lies in the buffer, outside the core
    qa = rec.qa
    assert (qa["rows_in_file"], qa["rows_after_filter"], qa["missing_key"], qa["duplicates"], qa["outside_buffer"],
            qa["rows_staged"]) == (7, 6, 1, 1, 1, 3)
    assert (qa["mode"], qa["precedence"]) == ("merge", 50)
    assert rec.snapshots[0].startswith("opx.test_substations@")


def test_switch_states_come_through_an_explicit_value_map(opx):
    root, _ = opx
    rec = staging.stage("import.opx_lines", TERR, root=root)[0]
    t = gpq.read_canonical(root / "staging" / TERR.id / "stg_import_opx_lines.parquet")
    assert list(t["normally_open"]) == [False, True, None]
    assert rec.qa["values_not_in_map"] == {"normally_open": 1}  # INCONNU stays unknown, and is counted
    assert (rec.qa["mode"], rec.qa["replaces"]) == ("replace", "elec_distribution")


def test_each_mapping_declares_how_it_enters_a_release(tmp_path):
    """Decision D-OPX: replace for a network delivered whole (lines and switches), merge for attributes of existing
    assets; switch states never merge onto open-data links, and a merge must bring some attribute."""
    bad = tmp_path / "bad.yaml"
    bad.write_text(SUBS_MAPPING.replace("mode: merge\n", ""), encoding="utf-8")
    with pytest.raises(ValueError, match="mode"):
        gm.load_mapping(bad)
    bad.write_text(LINES_MAPPING.replace("mode: replace", "mode: merge"), encoding="utf-8")
    with pytest.raises(ValueError, match="normally_open"):
        gm.load_mapping(bad)
    bad.write_text(SUBS_MAPPING.replace(
        "columns:\n  name: NOM\n  voltage_kv: {field: TENSION, transform: kv_from_label}\n  operator: {const: Operator X}\n",
        ""), encoding="utf-8")
    with pytest.raises(ValueError, match="maps no column"):
        gm.load_mapping(bad)
    ok = tmp_path / "ok.yaml"
    ok.write_text(SUBS_MAPPING.replace("mode: merge", "mode: replace"), encoding="utf-8")
    assert gm.replaced_subsystem(gm.load_mapping(ok)) == "elec_distribution"


def test_a_missing_field_in_the_next_delivery_fails_the_fetch(opx):
    root, _ = opx
    write_delivery(drop_field="TENSION")
    with pytest.raises(DriftError, match="TENSION"):
        fetch_snapshot(SUBS, TERR, root=root)


def test_mappings_cannot_invent_columns_or_classes(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text(SUBS_MAPPING.replace("name: NOM", "criticality: NOM"), encoding="utf-8")
    with pytest.raises(ValueError, match="criticality"):
        gm.load_mapping(bad)
    bad.write_text(SUBS_MAPPING.replace("class: sub_primary", "class: substation"), encoding="utf-8")
    with pytest.raises(ValueError, match="not a class"):
        gm.load_mapping(bad)
    bad.write_text(LINES_MAPPING.replace("{field: POSITION, map: {OUVERT: true, FERME: false}}",
                                         "{field: POSITION, const: true}"), encoding="utf-8")
    with pytest.raises(ValueError, match="either"):
        gm.load_mapping(bad)


def test_local_files_stay_under_data_imports():
    from resilink.etl.connectors import LocalFileConnector

    with pytest.raises(ValueError, match="data/imports"):
        LocalFileConnector()._path(SUBS.model_copy(update={"dataset": "../../secrets.gpkg"}))


def test_kv_labels():
    assert [gm.kv_from_label(v) for v in ("63 kV", "20000 V", "HTA", "225", 90, "HTB")][:5] == [63.0, 20.0, 20.0, 225.0, 90.0]
    assert np.isnan(gm.kv_from_label("HTB"))


# --- switch states in the connectivity model ------------------------------------------------------------------
# elec: S (source) - A - B, plus a tie A - B through a normally-open link: S-A, A-B (open), S-B
RIDS = ["elec.sub_tx:t:S", "elec.sub_mv_lv:t:A", "elec.sub_mv_lv:t:B"]


def ring(normally_open: list[float] | None) -> CompiledNetwork:
    supply = {"elec": sp.csr_array((1, 3))}
    return CompiledNetwork(
        release_id="ring-2026.01.0", rid=np.array(RIDS, dtype=object), layer=np.zeros(3, dtype=np.int8),
        cls=np.array(["sub_tx", "sub_mv_lv", "sub_mv_lv"], dtype=object), is_source=np.array([True, False, False]),
        xy=np.zeros((3, 2)), repair_median_h=np.ones(3), edge_rid=np.array(["e1", "e2", "e3"], dtype=object),
        edge_src=np.array([0, 1, 0]), edge_dst=np.array([1, 2, 2]),
        edge_cls=np.array(["cable_mv"] * 3, dtype=object), edge_repair_median_h=np.ones(3),
        edge_attr={} if normally_open is None else {"normally_open": np.array(normally_open, dtype=float)},
        cell_id=np.array(["c0"], dtype=object), cell_pop=np.array([1.0]), cell_commune=np.array(["x"], dtype=object),
        supply=supply, layer_has_source=np.array([True]), index={r: i for i, r in enumerate(RIDS)},
        edge_index={"e1": 0, "e2": 1, "e3": 2}, layer_names=("elec",))


@pytest.mark.parametrize("prepared", [False, True])
def test_as_operated_topology_keeps_normally_open_links_open(prepared):
    nodes, edges = np.ones(3, dtype=bool), np.array([True, True, False])  # S-B is cut
    net = ring([0.0, 1.0, np.nan])  # A-B is a normally-open tie
    meshed, operated = ConnectivityService(net), ConnectivityService(net, "as_operated")
    if prepared:
        for s in (meshed, operated):
            s.prepare(np.ones(3, dtype=bool), np.array([True, True, False]))
    assert list(meshed.served(nodes, edges)) == [True, True, True]  # A-B closes instantly (A-TOPO-01)
    assert list(operated.served(nodes, edges)) == [True, True, False]  # B stays on its cut feeder


def test_without_switch_data_both_topologies_agree():
    net = ring(None)
    nodes, edges = np.ones(3, dtype=bool), np.array([True, True, False])
    assert list(ConnectivityService(net, "as_operated").served(nodes, edges)) == \
        list(ConnectivityService(net).served(nodes, edges))
    assert ConnectivityParams().topology_mode == "meshed_optimistic"  # the default does not change results


def test_compiled_network_carries_declared_link_attributes(release):
    from resilink.network.compiled import _edge_attributes
    from resilink.registry import system_catalog

    edges = release.read("edges").sort_values("k").reset_index(drop=True)
    cable = edges.index[edges["class"] == "cable_mv"][:1]
    edges["normally_open"] = None
    edges.loc[cable, "normally_open"] = True
    attrs = _edge_attributes(system_catalog(), edges)
    assert attrs["normally_open"][cable[0]] == 1.0 and np.isnan(np.delete(attrs["normally_open"], cable[0])).all()
    assert "aerial_share" in attrs  # declared on overhead MV lines, present in the release
