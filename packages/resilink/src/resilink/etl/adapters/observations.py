"""Observed events (P1e proving ground): natural-disaster decrees -> ``stg_catnat_decrees``; mobile site outages ->
``obs_mobile_outages_<event>``.

* CatNat decrees (Géorisques API v1, per commune) say which communes the State recognised as hit, for which hazard
  and dates. They choose and delimit observed events.
* ARCEP's daily record of unavailable mobile sites is the truth the models are scored against. Repairs: the
  département code may carry a trailing space ("13 "), Free Mobile is written "Free", ANFR ids lose their leading
  zeros like in ARCEP's site list (D3). Each record gets the release id of its site,
  ``telecom.mobile_site:anfr:<id>-<MCC-MNC>``, the same as ``arcep.sites`` builds.
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from resilink.etl.staging import AdapterContext, Output, adapter

CATNAT = "georisques.catnat"
OPERATOR_CODES = {"orange": "20801", "sfr": "20810", "free": "20815", "free mobile": "20815",
                  "bouygues telecom": "20820"}


def _dates(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s, format="%d/%m/%Y", errors="coerce")


@adapter("georisques.catnat", version="1.0.0", sources=(CATNAT,), needs=("admin_areas",), produces=("stg_catnat_decrees",))
def catnat_decrees(ctx: AdapterContext) -> dict[str, Output]:
    """Natural-disaster decrees of the territory's communes: hazard, event dates, publication dates."""
    raw = pd.read_csv(ctx.path(CATNAT), dtype=str)
    admin = ctx.read("admin_areas")
    core = set(admin.loc[(admin["level"] == "commune") & admin["in_core"], "code"].astype(str))
    df = pd.DataFrame({
        "catnat_id": raw["code_national_catnat"], "code_insee": raw["code_insee"].str.zfill(5),
        "commune": raw["libelle_commune"], "hazard": raw["libelle_risque_jo"],
        "start": _dates(raw["date_debut_evt"]), "end": _dates(raw["date_fin_evt"]),
        "decree_published": _dates(raw["date_publication_arrete"]), "jo_published": _dates(raw["date_publication_jo"]),
    })
    df = df[df["code_insee"].isin(core)].sort_values(["start", "code_insee", "catnat_id"]).reset_index(drop=True)
    flood = df[df["hazard"].str.contains("Inondation|ubmersion", regex=True, na=False)]
    recent = flood[flood["start"] >= "2020-10-01"]
    qa = {"decrees": len(df), "communes": int(df["code_insee"].nunique()), "core_communes": len(core),
          "flood_decrees_since_2020_10": len(recent),
          "largest_recent_flood_events": {f"{s:%Y-%m-%d}/{e:%Y-%m-%d}": int(n) for (s, e), n in
                                          recent.groupby(["start", "end"])["code_insee"].nunique()
                                          .sort_values(ascending=False).head(5).items()}}
    return {"stg_catnat_decrees": Output(df, "public", qa)}


def _outages(ctx: AdapterContext, source_id: str) -> tuple[gpd.GeoDataFrame, dict]:
    t = ctx.territory
    raw = gpd.read_file(ctx.path(source_id))
    if raw.crs is None:
        raw = raw.set_crs("EPSG:4326")
    dep_raw = raw["departement"].astype("string")
    dep = dep_raw.str.strip().str.zfill(2)
    codes = {str(c) for c in t.selector.get("departement", [])}
    keep = dep.isin(codes).fillna(False).to_numpy(dtype=bool)
    spaces = int((dep_raw[keep] != dep_raw[keep].str.strip()).sum())
    raw = raw[keep].reset_index(drop=True)
    op = raw["operateur"].astype("string").str.strip()
    mcc = op.str.lower().map(OPERATOR_CODES)
    anfr = raw["station_anfr"].astype("string").str.strip()
    anfr = anfr.where(anfr.str.fullmatch(r"\d+").fillna(False)).str.zfill(10)
    rid = ("telecom.mobile_site:anfr:" + anfr + "-" + mcc).where(anfr.notna() & mcc.notna())
    extent = ctx.read("territory_extent").set_index("kind")
    geom = raw.geometry.to_crs(t.crs_metric)
    ok = geom.notna() & ~geom.is_empty
    in_core = np.zeros(len(raw), dtype=bool)
    in_core[ok.to_numpy()] = shapely.contains_xy(extent.geometry["core"], geom[ok].x.to_numpy(), geom[ok].y.to_numpy())
    out = gpd.GeoDataFrame({
        "day": pd.to_datetime(raw["jour"]), "rid": rid, "station_anfr": anfr, "operator": op, "mcc_mnc": mcc,
        "code_insee": raw["code_insee"].astype("string").str.strip().str.zfill(5), "commune": raw["commune"],
        "reason": raw["raison"].astype("string"), "detail": raw["detail"].astype("string"),
        "start": pd.to_datetime(raw["debut"], errors="coerce"), "end": pd.to_datetime(raw["fin"], errors="coerce"),
        "voice": raw["voix"].astype("string"), "data": raw["data"].astype("string"), "in_core": in_core,
        "geometry": geom.to_numpy(),
    }, geometry="geometry", crs=t.crs_metric).sort_values(["day", "operator", "station_anfr"]).reset_index(drop=True)
    meta = ctx.snapshots[source_id].metadata.raw
    per_day = out.groupby(out["day"].dt.strftime("%Y-%m-%d")).size()
    qa = {"records": len(out), "days": int(out["day"].nunique()), "missing_days": meta.get("missing_days", []),
          "sites": int(out[["station_anfr", "operator"]].drop_duplicates().shape[0]),
          "unplanned_records": int((out["reason"] == "INT").sum()),
          "departement_codes_with_spaces_repaired": spaces,
          "operators_unmapped": sorted(set(op[mcc.isna()].dropna())),
          "records_without_anfr_id": int(anfr.isna().sum()), "records_without_position": int((~ok).sum()),
          "records_per_day": {k: int(v) for k, v in per_day.items()}}
    return out, qa


@adapter("arcep.outages_2026_10", version="1.0.0", sources=("arcep.outages_2026_10",), needs=("territory_extent",),
         produces=("obs_mobile_outages_2026_10",))
def outages_2026_10(ctx: AdapterContext) -> dict[str, Output]:
    """Mobile sites declared unavailable, day by day, around the floods of 18-20 October 2026 (territory only)."""
    frame, qa = _outages(ctx, "arcep.outages_2026_10")
    return {"obs_mobile_outages_2026_10": Output(frame, "internal", qa)}
