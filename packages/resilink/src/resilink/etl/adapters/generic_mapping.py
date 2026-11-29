"""Generic mapping importer (blueprint §5.3, roadmap OPX): an operator's file becomes a staged table without code.

A mapping file in ``configs/imports/<name>.yaml`` says which source to read (a ``local_file`` entry of
``configs/sources.yaml``, so the delivery is snapshotted and drift-gated like open data), which class of which system
its rows are, how to build their stable ids, and how its fields fill the canonical columns. Each mapping registers an
adapter ``import.<name>`` producing ``stg_import_<name>``; the mapping's content hash is part of the adapter version,
so a staged table records exactly which mapping made it.

Mappings hold no code: a column is a field, a constant, or a field through a fixed transform or an explicit value
map. Target columns are the common ones (name, operator, status, voltage_kv) and the attributes the system pack
declares for the class (e.g. ``normally_open`` on electricity links), so an import cannot invent columns the models
do not know. Rows without a key, with a key that cannot form an id, duplicated, or outside the territory buffer are
dropped and counted in the QA record. Imports default to the restricted tier (ADR-0005).

Each mapping declares how its import enters a release (decision D-OPX, 2026-11-29):

- ``mode: replace``: the operator delivers a network (lines and switches) for the whole area. It replaces the
  open-data subsystem its class belongs to (e.g. ``elec_distribution``), so the network and its switches come from
  one source.
- ``mode: merge``: the operator adds attributes to assets the release already has, such as backup duration at
  substations or flood-protection height. Rows are matched by native key, then position, and ranked by
  ``precedence``; rows that match no asset are not added. Partial deliveries are fine, and nothing about how the
  network connects changes, so attributes that do (``normally_open``) are refused in this mode.

The release builder does not take imports yet (roadmap OPX2): they stop at staging.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from pydantic import BaseModel, ConfigDict, Field, model_validator

from resilink.domain.ids import RID_PATTERN
from resilink.etl.staging import ADAPTERS, Adapter, AdapterContext, Output
from resilink.io.hashing import stable_hash
from resilink.io.paths import load_yaml, resolve
from resilink.registry import system_catalog

IMPORTS_DIR = "configs/imports"
COMMON_COLUMNS = {"name": "text", "operator": "text", "status": "text", "voltage_kv": "kV"}
_KEY_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")
# Attributes that change how a network connects: they make sense only with the lines they belong to, so they come in
# a replace mapping, never merged onto open-data links (decision D-OPX).
REPLACE_ONLY = frozenset({"normally_open"})


class ColumnMap(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str | None = None
    const: str | float | bool | None = None
    transform: Literal["str", "float", "int", "upper", "lower", "kv_from_label"] | None = None
    map: dict[str, str | float | bool] | None = Field(None, description="Explicit value map; values not listed are unknown")

    @model_validator(mode="after")
    def _one_source(self) -> ColumnMap:
        if (self.field is None) == (self.const is None):
            raise ValueError("a column takes either `field` or `const`")
        if self.const is not None and (self.transform or self.map):
            raise ValueError("a constant takes no transform or map")
        if self.transform and self.map:
            raise ValueError("use a transform or a map, not both")
        return self


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    layer: str
    cls: str = Field(alias="class")


class IdSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ns: str = Field(pattern=r"^[a-z0-9_]+$", description="Namespace of the ids, e.g. the operator's short name")
    key_field: str


class PointFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: str
    y: str


class Mapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adapter: Literal["generic_mapping"]
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    source_id: str
    target: Target
    mode: Literal["replace", "merge"] = Field(
        description="How the import enters a release (D-OPX): replace the open-data subsystem of its class with the "
                    "operator's network, or merge attributes into assets the release already has")
    id: IdSpec
    columns: dict[str, str | ColumnMap] = Field(default_factory=dict)
    where: dict[str, list[str]] = Field(default_factory=dict, description="Keep rows whose field is in the list")
    points: PointFields | None = Field(None, description="Table without geometry: point coordinates from two fields")
    crs: str | None = Field(None, description="CRS of the file when it declares none (required for `points`)")
    precedence: int = Field(50, ge=0, le=100, description="merge: rank against other sources of the same assets")
    sensitivity: Literal["public", "internal", "restricted"] = "restricted"
    licence: str
    provenance: dict[str, Any] = Field(default_factory=dict)

    def column_maps(self) -> dict[str, ColumnMap]:
        return {k: ColumnMap(field=v) if isinstance(v, str) else v for k, v in self.columns.items()}


def allowed_columns(layer: str, cls: str) -> dict[str, str]:
    """Columns an import may fill for a class: the common ones and the pack's declared attributes (name -> unit)."""
    pack = system_catalog().pack(layer)
    if cls not in (*pack.node_classes, *pack.link_classes):
        raise ValueError(f"class {cls!r} is not a class of system {layer!r} "
                         f"(nodes {list(pack.node_classes)}, links {list(pack.link_classes)})")
    return {**COMMON_COLUMNS, **{k: v.unit for k, v in pack.attributes.get(cls, {}).items()}}


def load_mapping(path: Path) -> Mapping:
    raw = load_yaml(path) or {}
    raw.setdefault("name", path.stem)
    m = Mapping.model_validate(raw)
    if m.name != path.stem:
        raise ValueError(f"{path.name}: `name` must be the file name ({path.stem!r})")
    allowed = allowed_columns(m.target.layer, m.target.cls)
    unknown = sorted(set(m.columns) - set(allowed))
    if unknown:
        raise ValueError(f"{path.name}: columns {unknown} are not known for {m.target.layer}.{m.target.cls}; "
                         f"allowed: {sorted(allowed)}")
    if m.points and not m.crs:
        raise ValueError(f"{path.name}: point coordinates need `crs`")
    if m.mode == "replace" and replaced_subsystem(m) is None:
        raise ValueError(f"{path.name}: class {m.target.cls!r} belongs to no subsystem of {m.target.layer!r}, so a "
                         "replace mapping has nothing to replace; use mode: merge")
    if m.mode == "merge":
        if not m.columns:
            raise ValueError(f"{path.name}: a merge mapping adds attributes to existing assets, but maps no column")
        topo = sorted(set(m.columns) & REPLACE_ONLY)
        if topo:
            raise ValueError(f"{path.name}: {topo} change how the network connects and come only with the lines they "
                             "belong to: deliver the network with mode: replace (decision D-OPX)")
    return m


def replaced_subsystem(m: Mapping) -> str | None:
    """The open-data subsystem a replace mapping takes over: the one its target class belongs to."""
    return system_catalog().pack(m.target.layer).subsystem_of(m.target.cls)


def kv_from_label(v: Any) -> float:
    """'63 kV' -> 63.0, '20000 V' -> 20.0, 'HTA' -> 20.0 (French MV), 'HTB' -> NaN (too broad), numbers as kV."""
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return np.nan
    if isinstance(v, int | float):
        return float(v)
    s = str(v).strip().upper().replace(",", ".")
    if s == "HTA":
        return 20.0
    hit = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*(KV|V)?$", s.replace(" ", ""))
    if not hit:
        return np.nan
    x = float(hit.group(1))
    return x / 1000.0 if hit.group(2) == "V" else x


def _column(frame: pd.DataFrame, spec: ColumnMap, n: int) -> tuple[pd.Series, int]:
    """The column's values and the count of values the map did not know."""
    if spec.const is not None:
        return pd.Series([spec.const] * n, index=frame.index), 0
    if spec.field not in frame.columns:
        raise KeyError(f"field {spec.field!r} is not in the file (fields: {sorted(map(str, frame.columns))})")
    raw = frame[spec.field]
    if spec.map is not None:
        keyed = raw.astype("string").str.strip()
        out = keyed.map(spec.map)
        return out.astype(object).where(out.notna(), None), int((keyed.notna() & out.isna()).sum())
    t = spec.transform
    if t in (None, "str"):
        return raw.astype("string").str.strip(), 0
    if t == "upper":
        return raw.astype("string").str.strip().str.upper(), 0
    if t == "lower":
        return raw.astype("string").str.strip().str.lower(), 0
    if t == "float":
        return pd.to_numeric(raw, errors="coerce").astype(float), 0
    if t == "int":
        return pd.to_numeric(raw, errors="coerce").round().astype("Int64"), 0
    return raw.map(kv_from_label).astype(float), 0  # kv_from_label


def run_mapping(m: Mapping, ctx: AdapterContext) -> dict[str, Output]:
    spec = ctx.sources[m.source_id]
    path = ctx.path(m.source_id)
    if m.points:
        df = gpd.read_file(path, layer=spec.layer) if spec.format != "csv" else pd.read_csv(path, sep=spec.delimiter,
                                                                                               dtype=str)
        xy = df[[m.points.x, m.points.y]].apply(pd.to_numeric, errors="coerce")
        gdf = gpd.GeoDataFrame(df.drop(columns="geometry", errors="ignore"),
                               geometry=gpd.points_from_xy(xy[m.points.x], xy[m.points.y]), crs=m.crs)
    else:
        gdf = gpd.read_file(path, layer=spec.layer)
        if gdf.crs is None:
            if not m.crs:
                raise ValueError(f"{m.source_id}: the file declares no CRS; set `crs` in the mapping")
            gdf = gdf.set_crs(m.crs)
    qa: dict[str, Any] = {"rows_in_file": len(gdf), "crs_in": str(gdf.crs), "mode": m.mode,
                          **({"replaces": replaced_subsystem(m)} if m.mode == "replace" else {"precedence": m.precedence}),
                          "mapping_sha": stable_hash(m.model_dump(mode="json"), n=12)}
    for fld, keep in m.where.items():
        gdf = gdf[gdf[fld].astype("string").str.strip().isin(keep)]
    qa["rows_after_filter"] = len(gdf)
    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty]
    qa["rows_without_geometry"] = qa["rows_after_filter"] - len(gdf)

    key = gdf[m.id.key_field].astype("string").str.strip().str.replace(r"\s+", "_", regex=True)
    missing = key.isna() | (key == "")
    invalid = ~missing & ~key.fillna("").str.match(_KEY_RE)
    qa["missing_key"], qa["invalid_key"] = int(missing.sum()), int(invalid.sum())
    qa["invalid_key_examples"] = sorted(key[invalid].astype(str).unique())[:5]
    gdf, key = gdf[~missing & ~invalid].copy(), key[~missing & ~invalid]
    rid = f"{m.target.layer}.{m.target.cls}:{m.id.ns}:" + key.astype(str)
    if not rid.str.match(RID_PATTERN).all():  # the key check above guarantees it; kept as a hard stop
        raise ValueError(f"{m.name}: ids outside the rid grammar: {sorted(rid[~rid.str.match(RID_PATTERN)])[:3]}")
    gdf["rid"], gdf["source_key"] = rid.to_numpy(), key.astype(str).to_numpy()
    dup = gdf["rid"].duplicated()
    qa["duplicates"] = int(dup.sum())
    gdf = gdf[~dup]

    gdf = gdf.to_crs(ctx.territory.crs_metric)
    extent = ctx.read("territory_extent").set_index("kind")
    core, grown = extent.geometry["core"], extent.geometry["buffer"]
    geoms = gdf.geometry.to_numpy()
    inside = shapely.intersects(geoms, grown)
    qa["outside_buffer"] = int((~inside).sum())
    gdf = gdf[inside]

    out = gpd.GeoDataFrame({"rid": gdf["rid"].to_numpy(), "layer": m.target.layer, "class": m.target.cls,
                            "source_key": gdf["source_key"].to_numpy()}, geometry=gdf.geometry.to_numpy(),
                           crs=ctx.territory.crs_metric)
    unmapped: dict[str, int] = {}
    for col, cspec in sorted(m.column_maps().items()):
        values, unknown = _column(gdf, cspec, len(gdf))
        out[col] = values.to_numpy()
        if unknown:
            unmapped[col] = unknown
    out["in_core"] = shapely.intersects(out.geometry.to_numpy(), core)
    out = out.sort_values("rid").reset_index(drop=True)
    qa |= {"values_not_in_map": unmapped, "rows_staged": len(out), "in_core": int(out["in_core"].sum())}
    return {f"stg_import_{m.name}": Output(out, m.sensitivity, qa)}


def register_mappings(directory: Path | None = None) -> list[str]:
    """Register one adapter per mapping file (``import.<name>``); returns their ids."""
    directory = directory or resolve(IMPORTS_DIR)
    ids = []
    for path in sorted(Path(directory).glob("*.yaml")):
        m = load_mapping(path)
        sha = stable_hash(m.model_dump(mode="json"), n=8)

        def run(ctx: AdapterContext, m: Mapping = m) -> dict[str, Output]:
            return run_mapping(m, ctx)

        aid = f"import.{m.name}"
        ADAPTERS[aid] = Adapter(id=aid, version=f"1.0.0+{sha}", sources=(m.source_id,),
                                produces=(f"stg_import_{m.name}",), run=run, needs=("territory_extent",),
                                description=f"Operator import: {m.target.layer}.{m.target.cls} from {m.source_id}")
        ids.append(aid)
    return ids


register_mappings()
