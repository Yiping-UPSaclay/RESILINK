"""Wildfire hazard data (roadmap W1): an event catalogue of past fires, the fire record that checks its rates, and the
département's hazard map. Checked on the sources 2026-11-29.

* ``effis.burnt_areas``: EFFIS burnt areas (WFS layer ``modis.ba.poly``, seasons 2016 onward) become wildfire
  events. Each mapped fire is one scenario of the set ``effis_burnt_areas`` (``set_kind: event_catalogue``) with
  the annual rate 1/n, n being the number of complete seasons in the record (assumption A-FIRE-01): a season counts
  once the snapshot was taken after 31 October of its year. Its polygon becomes a footprint of intensity 1
  ("burnt"); the fragility of each asset class says what being inside a burnt area does (W2). EFFIS maps fires of
  about 30 ha and more, smaller ones since Sentinel-2 (2018), and its dates "may not correspond to the date of
  ignition and extinction" (A-FIRE-02). Polygons are kept whole when they meet the territory buffer.
* ``bdiff.incendies``: BDIFF fire records of the core since 1973 (no geometry). Their burnt area per campaign checks
  the catalogue (release gate ``wildfire_catalogue_vs_bdiff``), and their history measures how the fire regime
  changed: the yearly area burnt by fires of 30 ha and more over all campaigns, divided by the same over the
  campaigns the catalogue covers, is the factor a "historical regime" sensitivity scales the rates by (A-FIRE-03).
  Columns are renamed to English; values are kept as published (areas in m2, as BDIFF's terms require).
* ``ddtm13.alea_subi``: the DDTM 13 hazard map "aléa subi" (June 2014, six classes from "très faible à nul" to
  "exceptionnel", vectorised from a 30 m raster) as hazard zones (A-FIRE-04).
"""

from __future__ import annotations

import fnmatch
import io
import zipfile

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely

from resilink.etl.connectors import bdiff_lines, bdiff_selection
from resilink.etl.staging import AdapterContext, Output, adapter

EVENT_SET = "effis_burnt_areas"
EFFIS_GENERATOR = "effis.burnt_areas@1.0.0"
FIRST_SEASON = 2016  # first season of the WFS layer modis.ba.poly (checked 2026-11-29)
SEASON_CLOSED = (10, 31)  # a season is complete once the snapshot was taken after this day (month, day) of its year
EFFIS_FIELDS = ("id", "FIREDATE", "FINALDATE", "PROVINCE", "COMMUNE", "AREA_HA")
LARGE_HA = 30.0  # EFFIS's nominal mapping threshold before Sentinel-2; BDIFF statistics use the same bound
BDIFF_COLUMNS = {
    "Année": "campaign", "Numéro": "number", "Département": "departement", "Code INSEE": "insee",
    "Nom de la commune": "commune", "Date de première alerte": "alert_at", "Surface parcourue (m2)": "area_m2",
    "Surface forêt (m2)": "forest_m2", "Surface maquis garrigues (m2)": "scrub_m2",
    "Autres surfaces naturelles hors forêt (m2)": "other_natural_m2", "Surfaces agricoles (m2)": "agricultural_m2",
    "Autres surfaces (m2)": "other_m2", "Surface autres terres boisées (m2)": "other_wooded_m2",
    "Surfaces non boisées naturelles (m2)": "non_wooded_natural_m2",
    "Surfaces non boisées artificialisées (m2)": "non_wooded_artificial_m2",
    "Surfaces non boisées (m2)": "non_wooded_m2", "Précision des surfaces": "area_precision",
    "Type de peuplement": "stand_type", "Nature": "cause", "Décès ou bâtiments touchés": "deaths_or_buildings",
    "Nombre de décès": "deaths", "Nombre de bâtiments totalement détruits": "buildings_destroyed",
    "Nombre de bâtiments partiellement détruits": "buildings_damaged", "Précision de la donnée": "data_precision",
}
ALEA_CLASSES = {1: ("Très faible à nul", "very_low"), 2: ("Faible", "low"), 3: ("Moyen", "moderate"),
                4: ("Fort", "high"), 5: ("Très fort", "very_high"), 6: ("Exceptionnel", "exceptional")}
ALEA_MAP = "ddtm13_alea_subi_2014"


def _polygons(gdf: gpd.GeoDataFrame) -> tuple[gpd.GeoDataFrame, int]:
    """Valid polygonal geometries (invalid ones repaired, counted); empty results dropped."""
    bad = ~gdf.geometry.is_valid
    if bad.any():
        gdf = gdf.copy()
        fixed = shapely.make_valid(gdf.geometry[bad].to_numpy(), method="structure", keep_collapsed=False)
        gdf.loc[bad, "geometry"] = [g if g.geom_type in ("Polygon", "MultiPolygon") else
                                    shapely.union_all([p for p in shapely.get_parts(g)
                                                       if p.geom_type in ("Polygon", "MultiPolygon")])
                                    for g in fixed]
    return gdf[~gdf.geometry.is_empty & gdf.geometry.notna()], int(bad.sum())


def last_complete_season(retrieved_at: pd.Timestamp) -> int:
    """The latest fire season a snapshot taken at ``retrieved_at`` holds in full (A-FIRE-01)."""
    t = pd.Timestamp(retrieved_at)
    return t.year if (t.month, t.day) > SEASON_CLOSED else t.year - 1


@adapter("effis.burnt_areas", version="1.0.0", sources=("effis.burnt_areas",), needs=("territory_extent",),
         produces=("stg_wildfire_scenarios", "stg_wildfire_footprints"))
def effis_burnt_areas(ctx: AdapterContext) -> dict[str, Output]:
    """Wildfire events from EFFIS burnt areas meeting the territory buffer: one scenario and one footprint each."""
    t = ctx.territory
    extent = ctx.read("territory_extent").set_index("kind")
    core, grown = extent.geometry["core"], extent.geometry["buffer"]
    shapely.prepare(grown)
    raw = gpd.read_file(ctx.path("effis.burnt_areas"))
    missing = [f for f in EFFIS_FIELDS if f not in raw.columns]
    if missing:
        raise ValueError(f"EFFIS burnt areas lack fields {missing}")
    raw["start"] = pd.to_datetime(raw["FIREDATE"])
    raw["season"] = raw["start"].dt.year.astype(int)
    last = last_complete_season(ctx.snapshots["effis.burnt_areas"].retrieved_at)
    incomplete = raw[raw["season"] > last]
    early = raw[raw["season"] < FIRST_SEASON]
    if len(early):
        raise ValueError(f"EFFIS burnt areas before {FIRST_SEASON} ({len(early)}): the record's first season moved")
    gdf, repaired = _polygons(raw[raw["season"] <= last].to_crs(t.crs_metric))
    meets = shapely.intersects(gdf.geometry.to_numpy(), grown)
    outside = int((~meets).sum())
    gdf = gdf[meets].copy()
    n_seasons = last - FIRST_SEASON + 1
    rate = 1.0 / n_seasons

    geoms = gdf.geometry.to_numpy()
    gdf["scenario_id"] = "effis_" + gdf["id"].astype(int).astype(str)
    if gdf["scenario_id"].duplicated().any():
        raise ValueError(f"duplicate EFFIS ids: {gdf.loc[gdf['scenario_id'].duplicated(), 'id'].tolist()[:5]}")
    gdf["mapped_area_ha"] = np.round(shapely.area(geoms) / 1e4, 2)
    gdf["core_area_ha"] = np.round(shapely.area(shapely.intersection(geoms, core)) / 1e4, 2)
    gdf = gdf.sort_values("scenario_id").reset_index(drop=True)

    scenarios = pd.DataFrame({
        "scenario_id": gdf["scenario_id"], "hazard": "wildfire", "set_id": EVENT_SET, "set_kind": "event_catalogue",
        "return_period_y": float(n_seasons), "annual_rate": rate, "im_type": "burnt", "im_unit": "1",
        "generator": EFFIS_GENERATOR, "sensitivity": "public", "season": gdf["season"].astype(int),
        "fire_start": gdf["start"].dt.strftime("%Y-%m-%dT%H:%M"),
        "fire_end": pd.to_datetime(gdf["FINALDATE"]).dt.strftime("%Y-%m-%dT%H:%M"),
        "area_ha": pd.to_numeric(gdf["AREA_HA"], errors="coerce").astype(float),
        "mapped_area_ha": gdf["mapped_area_ha"], "core_area_ha": gdf["core_area_ha"],
        "commune": gdf["COMMUNE"].fillna("").astype(str), "province": gdf["PROVINCE"].fillna("").astype(str),
        "effis_id": gdf["id"].astype(int).astype(str),
    })
    footprints = gpd.GeoDataFrame({
        "scenario_id": gdf["scenario_id"], "band": "burnt", "im_min": 1.0, "im_max": 1.0,
        "season": gdf["season"].astype(int), "geometry": gdf.geometry.to_numpy()}, geometry="geometry", crs=t.crs_metric)

    by_season = {int(s): {"events": len(g), "area_ha": round(float(g["area_ha"].sum()), 1),
                          "core_area_ha": round(float(g["core_area_ha"].sum()), 1)}
                 for s, g in scenarios.groupby("season")}
    largest = scenarios.nlargest(5, "area_ha")[["scenario_id", "fire_start", "commune", "area_ha"]]
    qa = {"events": len(scenarios), "first_season": FIRST_SEASON, "last_season": last, "seasons": n_seasons,
          "annual_rate_per_event": round(rate, 6), "by_season": by_season,
          "events_in_core": int((scenarios["core_area_ha"] > 0).sum()),
          "events_under_30_ha": int((scenarios["area_ha"] < LARGE_HA).sum()),
          "dropped_incomplete_season": len(incomplete), "dropped_outside_buffer": outside,
          "geometries_repaired": repaired, "largest": largest.to_dict("records")}
    return {"stg_wildfire_scenarios": Output(scenarios, "public", {"events": len(scenarios), "set": EVENT_SET}),
            "stg_wildfire_footprints": Output(footprints, "public", qa)}


def regime(records: pd.DataFrame, first: int, last: int) -> dict[str, object]:
    """Fires of at least LARGE_HA per campaign, over all campaigns and over [first, last] (A-FIRE-03)."""
    large = records[records["area_m2"] >= LARGE_HA * 1e4]
    years_all = int(records["campaign"].max() - records["campaign"].min() + 1)
    window = large[(large["campaign"] >= first) & (large["campaign"] <= last)]
    years_win = last - first + 1
    all_ha = float(large["area_m2"].sum()) / 1e4 / years_all
    win_ha = float(window["area_m2"].sum()) / 1e4 / years_win
    decades = {}
    for d, g in large.groupby((large["campaign"] // 10) * 10):
        n = min(int(d) + 10, int(records["campaign"].max()) + 1) - max(int(d), int(records["campaign"].min()))
        decades[int(d)] = {"fires_per_year": round(len(g) / n, 2), "ha_per_year": round(float(g["area_m2"].sum()) / 1e4 / n, 1)}
    return {"threshold_ha": LARGE_HA, "campaigns": [int(records["campaign"].min()), int(records["campaign"].max())],
            "all": {"fires_per_year": round(len(large) / years_all, 2), "ha_per_year": round(all_ha, 1)},
            "window": {"campaigns": [first, last], "fires_per_year": round(len(window) / years_win, 2),
                       "ha_per_year": round(win_ha, 1)},
            "historical_to_window_area_ratio": round(all_ha / win_ha, 3) if win_ha > 0 else None,
            "by_decade": decades}


@adapter("bdiff.incendies", version="1.0.0", sources=("bdiff.incendies_13",), produces=("stg_wildfire_records",))
def bdiff_records(ctx: AdapterContext) -> dict[str, Output]:
    """BDIFF fire records of the core since 1973, columns in English, values as published."""
    preamble, table = bdiff_lines(ctx.path("bdiff.incendies_13"))
    df = pd.read_csv(io.StringIO("\n".join(table)), sep=";", dtype=str, keep_default_na=False)
    missing = [c for c in BDIFF_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"BDIFF export lacks columns {missing}")
    df = df[list(BDIFF_COLUMNS)].rename(columns=BDIFF_COLUMNS)
    for c in ("campaign", "number"):
        df[c] = df[c].astype(int)
    for c in [c for c in df.columns if c.endswith("_m2")] + ["deaths", "buildings_destroyed", "buildings_damaged"]:
        df[c] = pd.to_numeric(df[c].str.replace(",", "."), errors="coerce")
    if df["area_m2"].isna().any():
        raise ValueError(f"{int(df['area_m2'].isna().sum())} BDIFF records without a burnt area")
    if df.duplicated(["campaign", "number", "departement"]).any():
        raise ValueError("duplicate BDIFF records (campaign, number)")
    df = df.sort_values(["campaign", "number"]).reset_index(drop=True)
    by_campaign = {int(y): round(float(g.sum()) / 1e4, 1) for y, g in df.groupby("campaign")["area_m2"]}
    qa = {"records": len(df), "selection": bdiff_selection(preamble), "burnt_ha_by_campaign": by_campaign,
          "regime": regime(df, FIRST_SEASON, int(df["campaign"].max())),
          "causes": df["cause"].replace("", "not stated").value_counts().to_dict()}
    return {"stg_wildfire_records": Output(df, "public", qa)}


@adapter("ddtm13.alea_subi", version="1.0.0", sources=("ddtm13.alea_subi",), needs=("territory_extent",),
         produces=("stg_wildfire_hazard_zones",))
def alea_subi(ctx: AdapterContext) -> dict[str, Output]:
    """The DDTM 13 wildfire hazard map (aléa subi, June 2014) as hazard zones of six classes."""
    t = ctx.territory
    spec = ctx.sources["ddtm13.alea_subi"]
    zpath = ctx.path("ddtm13.alea_subi")
    names = zipfile.ZipFile(zpath).namelist()
    shp = [n for n in names if n.lower().endswith(".shp") and any(fnmatch.fnmatch(n, m) for m in spec.members)]
    if len(shp) != 1:
        raise ValueError(f"expected one aléa subi shapefile in {zpath.name}, found {shp}")
    gdf = pyogrio.read_dataframe(f"/vsizip/{zpath}/{shp[0]}", columns=["id", "gridcode", "subi"])
    if gdf.crs is None or gdf.crs.to_epsg() != int(t.crs_metric.split(":")[-1]):
        raise ValueError(f"aléa subi CRS {gdf.crs} is not {t.crs_metric}")
    codes = gdf["gridcode"].astype(int)
    pairs = set(zip(codes, gdf["subi"], strict=True))
    unknown = sorted(p for p in pairs if ALEA_CLASSES.get(p[0], ("",))[0] != p[1])
    if unknown:
        raise ValueError(f"aléa subi classes changed: {unknown[:6]}")
    gdf, repaired = _polygons(gdf.set_crs(t.crs_metric, allow_override=True))
    codes = gdf["gridcode"].astype(int)
    zones = gpd.GeoDataFrame({
        "zone_id": gdf["id"].astype(int).astype(str).to_numpy(), "hazard": "wildfire", "map_id": ALEA_MAP,
        "class_code": codes.to_numpy(), "class": codes.map(lambda c: ALEA_CLASSES[c][1]).to_numpy(),
        "class_label": gdf["subi"].to_numpy(), "geometry": gdf.geometry.to_numpy()},
        geometry="geometry", crs=t.crs_metric).sort_values("zone_id", key=lambda s: s.astype(int)).reset_index(drop=True)
    if zones["zone_id"].duplicated().any():
        raise ValueError("duplicate aléa subi ids")
    core = ctx.read("territory_extent").set_index("kind").geometry["core"]
    km2 = zones.assign(km2=shapely.area(zones.geometry.to_numpy()) / 1e6).groupby("class")["km2"].sum()
    qa = {"zones": len(zones), "km2_by_class": {k: round(float(v), 1) for k, v in km2.items()},
          "core_share_mapped": round(float(km2.sum() * 1e6 / core.area), 4), "geometries_repaired": repaired,
          "map": ALEA_MAP}
    return {"stg_wildfire_hazard_zones": Output(zones, "public", qa)}
