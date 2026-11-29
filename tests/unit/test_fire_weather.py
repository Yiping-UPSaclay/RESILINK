"""W3 fire weather: the FWI System against its standard test dataset, missing days, danger classes."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from resilink.etl import fwi as fw

REF = Path(__file__).resolve().parents[1] / "fixtures" / "fwi_van_wagner_pickett_1985.csv"


def reference() -> pd.DataFrame:
    return pd.read_csv(REF, comment="#")


def test_reproduces_the_standard_test_dataset_to_four_significant_digits():
    ref = reference()
    weather = pd.DataFrame({"station": "s", "date": pd.to_datetime(ref[["YR", "MON", "DAY"]].rename(
        columns={"YR": "year", "MON": "month", "DAY": "day"})), "temp": ref["TEMP"], "rh": ref["RH"], "ws": ref["WS"],
        "rain": ref["PREC"]})
    out = fw.daily(weather)
    assert len(out) == 48 and out["complete"].all()
    for ours, theirs in (("ffmc", "FFMC"), ("dmc", "DMC"), ("dc", "DC"), ("isi", "ISI"), ("bui", "BUI"),
                         ("fwi", "FWI"), ("dsr", "DSR")):
        np.testing.assert_allclose(out[ours], ref[theirs], rtol=5.01e-4, atol=1e-9, err_msg=ours)


def test_a_missing_day_keeps_the_codes_and_has_no_index():
    ref = reference().head(5)
    weather = pd.DataFrame({"station": "s", "date": pd.date_range("1985-04-13", periods=5), "temp": ref["TEMP"],
                            "rh": ref["RH"], "ws": ref["WS"], "rain": ref["PREC"]})
    weather.loc[2, "rh"] = np.nan  # day 3 missing an input
    gap = weather.drop(index=3)  # day 4 missing altogether
    out = fw.daily(gap).set_index("date")
    assert len(out) == 5 and out["complete"].tolist() == [True, True, False, False, True]
    d2, d3, d4 = out.iloc[1], out.iloc[2], out.iloc[3]
    assert (d3[["ffmc", "fwi"]].isna()).all() and (d4[["dmc", "fwi"]].isna()).all()
    full = fw.daily(weather.drop(index=[2, 3]).assign(date=pd.date_range("1985-04-13", periods=3)))
    assert out.iloc[4]["ffmc"] == pytest.approx(full.iloc[2]["ffmc"])  # day 5 starts from day 2's codes
    assert d2["ffmc"] == pytest.approx(reference().iloc[1]["FFMC"], rel=5.01e-4)


def test_stations_start_on_their_own_first_day():
    ref = reference().head(3)
    a = pd.DataFrame({"station": "a", "date": pd.date_range("1985-04-13", periods=3), "temp": ref["TEMP"],
                      "rh": ref["RH"], "ws": ref["WS"], "rain": ref["PREC"]})
    b = a.iloc[1:].assign(station="b", date=pd.date_range("1985-04-13", periods=2))
    out = fw.daily(pd.concat([a, b]))
    b_out = out[out.station == "b"]
    assert b_out["complete"].tolist() == [True, True, False]  # from its first day to the last day of the table
    assert out[out.station == "b"].iloc[0]["ffmc"] != out[out.station == "a"].iloc[1]["ffmc"]  # own start-up


def test_danger_classes_follow_effis_bounds():
    v = np.array([0.0, 5.19, 5.2, 11.2, 21.3, 37.9, 38.0, 50.0, 80.0, np.nan])
    assert fw.danger_class(v).tolist() == ["very_low", "very_low", "low", "moderate", "high", "high", "very_high",
                                          "extreme", "extreme", ""]
