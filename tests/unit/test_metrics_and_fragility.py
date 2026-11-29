from __future__ import annotations

import numpy as np
import pytest

from resilink.fragility.lognormal import FragilityCurve, FragilityLibrary
from resilink.risk.metrics import amplification_ratio, eal_from_return_periods, var_cvar


def test_var_cvar_uniform_losses():
    x = np.arange(1, 101, dtype=float)  # 1..100
    var, cvar = var_cvar(x, 0.95)
    assert var == 95.0
    assert cvar == pytest.approx(95.0 + (1 + 2 + 3 + 4 + 5) / 100 / 0.05)  # = 98.0 (mean of the top 5 % tail)
    assert cvar >= var


def test_eal_trapezoid_with_flat_tail():
    # AEP 0.1, 0.01, 0.001 with losses 10, 100, 1000
    eal = eal_from_return_periods(np.array([10, 100, 1000]), np.array([10.0, 100.0, 1000.0]))
    body = (0.1 - 0.01) * (10 + 100) / 2 + (0.01 - 0.001) * (100 + 1000) / 2
    assert eal == pytest.approx(body + 0.001 * 1000)


def test_amplification_ratio():
    assert amplification_ratio(30.0, 10.0) == 3.0
    assert np.isnan(amplification_ratio(5.0, 0.0))


def test_lognormal_fragility_median_and_zero_intensity():
    lib = FragilityLibrary(version="t", curves=[FragilityCurve(asset_class="x", median=1.0, beta=0.5, assumption_id="A")])
    p = lib.p_fail(np.array(["x", "x", "x", "unknown"]), np.array([1.0, 0.0, 10.0, 5.0]))
    assert p[0] == pytest.approx(0.5)
    assert p[1] == 0.0
    assert p[2] > 0.99
    assert p[3] == 0.0  # no curve -> never fails


def test_curve_families_constant_inside_a_footprint_and_per_km_of_line():
    lib = FragilityLibrary(version="t", hazard="wildfire", curves=[
        FragilityCurve(asset_class="site", family="constant", p=0.3, im_type="burnt", assumption_id="A"),
        FragilityCurve(asset_class="line", family="per_km", rate_per_km=0.5, im_type="burnt_length_km",
                       assumption_id="A"),
        FragilityCurve(asset_class="site", hazard="flood", median=1.0, beta=0.5, assumption_id="A")])
    p = lib.p_fail(np.array(["site", "site", "line", "line", "cable"]), np.array([1.0, 0.0, 2.0, 0.0, 3.0]))
    assert p.tolist() == pytest.approx([0.3, 0.0, 1 - np.exp(-1.0), 0.0, 0.0])  # cable: no curve, never fails
    assert lib.p_fail(np.array(["site"]), np.array([1.0]), hazard="flood")[0] == pytest.approx(0.5)  # a curve's own hazard


def test_a_curve_needs_the_parameters_of_its_family():
    with pytest.raises(ValueError, match="a per_km curve needs"):
        FragilityCurve(asset_class="line", family="per_km", assumption_id="A")
    with pytest.raises(ValueError, match=r"a lognormal curve needs \['beta'\]"):
        FragilityCurve(asset_class="x", median=1.0, assumption_id="A")


def test_event_catalogue_eal_is_rate_times_loss():
    from resilink.risk.metrics import eal_from_events

    assert eal_from_events(np.array([0.1, 0.1, 0.05]), np.array([100.0, 0.0, 40.0])) == pytest.approx(12.0)


def test_wildfire_library_loads_and_keeps_buried_assets_undamaged():
    from resilink.fragility.lognormal import load_library

    lib = load_library("configs/fragility/wildfire_v1.yaml")
    assert lib.hazard == "wildfire" and {c.family for c in lib.curves} == {"constant", "per_km"}
    p = lib.p_fail(np.array(["cable_mv", "pipeline_tx", "junction", "backhaul_logical"]), np.ones(4))
    assert not p.any()
    assert not load_library("configs/fragility/v1.yaml").p_fail(np.array(["mobile_site"]), np.ones(1),
                                                                hazard="wildfire").any()  # flood curves stay flood
