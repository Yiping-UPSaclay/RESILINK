"""Results by place (ADR-0013): names of scenarios, weights of a year, sums over people, outlines."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from resilink.experiments import places
from resilink.hazards.naming import scenario_title
from resilink.io.results import ResultsStore
from resilink.risk.metrics import eal_from_events, eal_from_return_periods


@pytest.mark.parametrize(("row", "title"), [
    ({"scenario_id": "tri2020_river_rp100", "hazard": "flood", "set_id": "tri2020_river", "return_period_y": 100.0}, "River flood, 100 years"),
    ({"scenario_id": "tri2020_sea_rp100cc", "hazard": "flood", "set_id": "tri2020_sea", "return_period_y": 100}, "Sea flood, 100 years, future climate"),
    ({"scenario_id": "flood_rp1000", "hazard": "flood", "set_id": "", "return_period_y": 1000}, "Flood, 1,000 years"),
    ({"scenario_id": "effis_1", "hazard": "wildfire", "set_kind": "event_catalogue", "commune": "Martigues",
      "fire_start": "2020-08-04T00:00"}, "Martigues fire, 4 August 2020"),
    ({"scenario_id": "effis_2", "hazard": "wildfire", "set_kind": "event_catalogue", "commune": float("nan"),
      "fire_start": None}, "Fire (effis_2)"),
    ({"scenario_id": "x", "hazard": None, "return_period_y": None}, "x"),
])
def test_a_scenario_is_named_by_what_it_is(row, title):
    assert scenario_title(row) == title


def _scenarios(**columns) -> pd.DataFrame:
    n = len(next(iter(columns.values())))
    known = {"set_kind": ["return_periods"] * n, "annual_rate": [np.nan] * n, "return_period_y": [np.nan] * n}
    return pd.DataFrame(known | columns, index=[f"s{i}" for i in range(n)])


def test_a_year_weighs_each_scenario_as_the_expected_annual_loss_does():
    loss = np.array([3.0, 40.0, 500.0, 7.0, 11.0])
    rows = _scenarios(set_id=["river"] * 3 + ["fires"] * 2, set_kind=["return_periods"] * 3 + ["event_catalogue"] * 2,
                      return_period_y=[10.0, 1000.0, 100.0, np.nan, np.nan], annual_rate=[0.1, 0.001, 0.01, 0.2, 0.5])
    expected = eal_from_return_periods(np.array([10.0, 1000.0, 100.0]), loss[:3]) + eal_from_events(np.array([0.2, 0.5]), loss[3:])
    assert float(places.year_weights(rows) @ loss) == pytest.approx(expected)


def test_no_year_without_knowing_how_often():
    assert places.year_weights(_scenarios(set_id=["a", "a"], return_period_y=[10.0, np.nan])) is None


def test_a_commune_averages_over_its_people_and_sums_their_hours(small_run):
    cells = places.results_by_place(small_run.run_id, "flood_rp1000", "elec", "cell").places
    communes = places.results_by_place(small_run.run_id, "flood_rp1000", "elec").places
    worst = communes.iloc[0]
    inside = cells[cells["commune"] == worst["id"]]
    assert worst["people_hours"] == pytest.approx((inside["people"] * inside["mean_outage_h"]).sum())
    assert worst["mean_outage_h"] * worst["people"] == pytest.approx(worst["people_hours"])
    assert worst["p_disruption"] * worst["people"] == pytest.approx((inside["people"] * inside["p_disruption"]).sum())
    assert communes["people_hours"].is_monotonic_decreasing
    only = places.results_by_place(small_run.run_id, "flood_rp1000", "elec", commune=worst["id"]).places
    assert only["id"].tolist() == [worst["id"]] and only.iloc[0]["people_hours"] == pytest.approx(worst["people_hours"])


def test_every_place_is_drawn_where_it_is(small_run, release):
    for level in places.LEVELS:
        found = places.results_by_place(small_run.run_id, "flood_rp1000", "telecom", level)
        drawn = places.outlined(found, release.release_id, level)["features"]
        assert [f["properties"]["id"] for f in drawn] == found.places["id"].tolist()
        assert all(f["geometry"]["type"] in ("Polygon", "MultiPolygon") for f in drawn)
        west, south, east, north = places.bounds(found, release.release_id, level)
        assert 3 < west < east < 7 and 42 < south < north < 45, "WGS84, in the south of France"


@pytest.mark.parametrize("asked", [("flood_rp7", "elec", None), ("flood_rp10", "water", None), ("flood_rp10", "elec", "99999")])
def test_what_the_run_does_not_have_is_said(small_run, asked):
    scenario, system, commune = asked
    with pytest.raises(ValueError, match=r"no (scenario|system|commune)"):
        places.results_by_place(small_run.run_id, scenario, system, commune=commune)


def test_the_measures_follow_the_run(small_run):
    manifest = ResultsStore().manifest(small_run.run_id)
    assert places.threshold_h(manifest) == 4.0
    for yearly in (False, True):
        for m in places.measures(4.0, yearly):
            assert list(m.breaks) == sorted(set(m.breaks)) and len(m.breaks) == 5  # one colour more than limits
