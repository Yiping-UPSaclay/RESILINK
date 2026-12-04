"""W2 wildfire model: a release derived from the synthetic territory with two fire events (one over part of the
network, one over nothing), the hazard model fire_footprints, the wildfire fragility library and the expected
annual loss of an event catalogue (A-RISK-03)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import box

from resilink.domain.config import ExperimentConfig
from resilink.experiments import run_experiment
from resilink.hazards.wildfire import FireFootprints, FireFootprintsParams
from resilink.io.release import load_release, publish_release
from resilink.io.results import ResultsStore
from resilink.network.compiled import compile_network

FIRE_A = box(888_000, 6_244_500, 892_000, 6_247_600)  # north-west of the synthetic network: substations, sites, lines
FIRE_B = box(870_000, 6_230_000, 871_000, 6_231_000)  # far from every asset
RATE = 0.1
RELEASE = "synthfire-2026.11.0"


def publish_fire_release(release, root: Path) -> Path:
    """The synthetic release plus a wildfire event catalogue of two events, published under its own id in ``root``."""
    tables = {name: (release.read(name), entry.sensitivity) for name, entry in release.manifest.tables.items()}
    scen, _ = tables["hazard_scenarios"]
    events = pd.DataFrame([{"scenario_id": sid, "hazard": "wildfire", "set_id": "fires", "set_kind": "event_catalogue",
                            "return_period_y": 1 / RATE, "annual_rate": RATE, "im_type": "burnt", "im_unit": "1",
                            "season": 2020, "area_ha": float(geom.area / 1e4)}
                           for sid, geom in (("fire_a", FIRE_A), ("fire_b", FIRE_B))])
    tables["hazard_scenarios"] = (pd.concat([scen.assign(set_kind="return_periods"), events], ignore_index=True),
                                  "public")
    foot, tier = tables["hazard_footprints"]
    fires = gpd.GeoDataFrame({"scenario_id": ["fire_a", "fire_b"], "band": "burnt", "im_min": 1.0, "im_max": 1.0,
                              "geometry": [FIRE_A, FIRE_B]}, crs=foot.crs)
    tables["hazard_footprints"] = (gpd.GeoDataFrame(pd.concat([foot, fires], ignore_index=True), geometry="geometry",
                                                    crs=foot.crs), tier)
    publish_release(RELEASE, tables, territory=dict(release.manifest.territory), root=root,
                    snapshots=[{"id": "synthetic@deterministic", "licence": "CC0 (generated)"}],
                    qa={"status": "pass", "note": "test fixture"}, licences={"all": "CC0-1.0 (synthetic)"})
    return root


@pytest.fixture(scope="module")
def fire_root(release, tmp_path_factory) -> Path:
    return publish_fire_release(release, tmp_path_factory.mktemp("fire"))


def fire_config(**restoration) -> ExperimentConfig:
    return ExperimentConfig.model_validate({
        "schema": 2, "experiment": "test_fire", "release": RELEASE,
        "orchestrator": {"model": "episode", "params": {"horizon_h": 72.0}},
        "design": {"sampler": "nested_mc", "outer": 3, "inner": 6, "seed": 11, "workers": 1},
        "components": {
            "hazard": {"model": "fire_footprints", "params": {"set_id": "fires", "skip_edge_classes": ["backhaul_logical"]}},
            "fragility": {"model": "lognormal_library", "params": {"library": "configs/fragility/wildfire_v1.yaml"}},
            "dependency": {"model": "proximity_softmax", "params": {"rules": "configs/dependencies/synthetic_v1.yaml"}},
            "service": {"default": {"model": "connectivity"}},
            "propagation": {"model": "topological_temporal"},
            "restoration": {"model": "independent_repair", "params": restoration},
            "consequence": [{"model": "people_hours", "params": {"disruption_threshold_h": 4}}],
        },
        "outputs": {"keep_traces": 2, "tier": "internal"},
    })


def test_events_carry_their_rate_and_lines_their_burnt_length(fire_root):
    rel = load_release(RELEASE, fire_root)
    net = compile_network(rel)
    haz = FireFootprints(FireFootprintsParams(set_id="fires", rate_scale=1.63), SimpleNamespace(release=rel, net=net))
    scen = {s.scenario_id: s for s in haz.scenarios()}
    assert sorted(scen) == ["fire_a", "fire_b"] and scen["fire_a"].set_id == "fires"
    assert scen["fire_a"].annual_rate == pytest.approx(RATE * 1.63)  # A-FIRE-03 sensitivity
    node_im, edge_im = haz.intensity(scen["fire_a"])
    assert set(np.unique(node_im)) == {0.0, 1.0} and node_im.sum() >= 7  # 4 sites and 3 substations at least
    ex = haz.exposure_table()
    lines = ex[(ex["scenario_id"] == "fire_a") & (ex["asset_kind"] == "edge")]
    km = lines.set_index("asset_rid")["exposed_length_m"] / 1000
    assert len(km) and all(edge_im[net.edge_index[r]] == pytest.approx(v) for r, v in km.items())
    assert not haz.intensity(scen["fire_b"])[0].any() and not haz.intensity(scen["fire_b"])[1].any()


def test_fire_footprints_refuses_what_is_not_an_event_catalogue(fire_root):
    rel = load_release(RELEASE, fire_root)
    setup = SimpleNamespace(release=rel, net=compile_network(rel))
    with pytest.raises(ValueError, match="no wildfire events in set 'synthetic_river'"):
        FireFootprints(FireFootprintsParams(set_id="synthetic_river"), setup)
    with pytest.raises(ValueError, match="not events of set"):
        FireFootprints(FireFootprintsParams(set_id="fires", scenarios=["flood_rp10"]), setup)


def test_wildfire_campaign_sums_rate_times_loss(fire_root):
    run = run_experiment(fire_config(median_h={"line_hv": 4.0}), store=ResultsStore(fire_root), data=fire_root)
    m = ResultsStore(fire_root).read(run.run_id, "metrics")
    allsec = m[m["sector"] == "all"].set_index(["metric", "scenario_id"])["value"]
    mean_a, mean_b = allsec[("mean_loss", "fire_a")], allsec[("mean_loss", "fire_b")]
    assert mean_a > 0 and mean_b == 0  # the fire over the network costs service, the one over nothing does not
    assert allsec[("eal_set", "fires")] == pytest.approx(RATE * (mean_a + mean_b), rel=1e-5)
    assert allsec[("eal", "annual")] == pytest.approx(allsec[("eal_set", "fires")])
    assert 0 < allsec[("eal_set_mc_rel_se", "fires")] < 1
    damage = ResultsStore(fire_root).read(run.run_id, "exposure")
    assert set(damage["scenario_id"]) == {"fire_a"} and set(damage["im_type"]) == {"burnt"}


def test_flood_model_ignores_the_fires_of_the_release(fire_root):
    from resilink.hazards.plugin import FloodFootprints, FloodFootprintsParams

    rel = load_release(RELEASE, fire_root)
    setup = SimpleNamespace(release=rel, net=compile_network(rel))
    flood = FloodFootprints(FloodFootprintsParams(), setup)
    assert [s.scenario_id for s in flood.scenarios()] == ["flood_rp10", "flood_rp100", "flood_rp1000"]
    assert all(s.annual_rate is None for s in flood.scenarios())  # integrated over return periods
    with pytest.raises(ValueError, match="not flood scenarios"):
        FloodFootprints(FloodFootprintsParams(scenarios=["fire_a"]), setup)


def test_repair_median_override_must_name_a_class_of_the_network(fire_root):
    with pytest.raises(ValueError, match="class 'line_mv_overhead'"):
        run_experiment(fire_config(median_h={"line_mv_overhead": 4.0}), store=ResultsStore(fire_root), data=fire_root)
