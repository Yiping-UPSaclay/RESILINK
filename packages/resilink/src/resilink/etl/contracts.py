"""Source register models and connector contract."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from resilink.domain.config import TerritoryConfig
from resilink.io.paths import load_yaml


class WcsCoverage(BaseModel):
    """One field of a model run served by a WCS (Météo-France's API portal): the coverage family, its level and the
    valid hours to fetch. The run (and the accumulation) complete the coverage id, e.g. ``T__HEIGHT___<run>``."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(description="Field name in the snapshot (e.g. temp, rh, ws, rain)")
    coverage: str = Field(description="Coverage family, e.g. T__HEIGHT, PRECIP__GROUND")
    height: int | None = Field(None, description="Height above ground in metres (subset height(...))")
    accumulation: str | None = Field(None, description="Accumulation period appended to the id, e.g. PT1H")
    utc_hours: list[int] | None = Field(None, description="Valid hours (UTC) to fetch; every step if omitted")


class SourceSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    provider: str
    connector: Literal["opendatasoft", "datafair", "wfs", "http_file", "georisques_api", "datagouv_series",
                       "local_file", "bdiff", "meteofrance_wcs"]
    base_url: str
    dataset: str = Field(description="Dataset id (portals), feature type (WFS), file path under base_url (http_file) "
                         "or under data/imports/ (local_file)")
    format: Literal["parquet", "geojson", "csv", "csv.gz", "zip", "pbf", "gpkg"] = "geojson"
    layer: str | None = Field(None, description="local_file: layer of a multi-layer file (GeoPackage)")
    territory_field: str | None = Field(None, description="Field used to filter by département")
    territory_value: Literal["code", "name"] = Field("code", description="Filter on département code or name")
    territory_mode: Literal["field", "buffer_bbox", "extent_bbox", "communes", "none"] = Field(
        "field", description="field: filter on territory_field; buffer_bbox (WFS): features in the bounding box of the "
        "territory's départements (from territory_layer) grown by the territory buffer; extent_bbox: features in the "
        "bounding box of the staged territory extent (stage ign.admin_express first); communes: the staged communes "
        "of the territory's core (APIs queried per commune); none: whole file")
    territory_layer: str | None = Field(None, description="WFS feature type holding the territory's départements")
    wfs_output_format: str = Field(
        "application/json", description="WFS: GetFeature output format, as the server names GeoJSON (MapServer: geojson)")
    wfs_srs: str | None = Field(
        None, description="WFS: CRS to request when the server cannot reproject to the territory's metric CRS (EFFIS "
        "serves EPSG:4326 only); the adapter reprojects")
    members: list[str] = Field(default_factory=list, description="http_file archives: members to inspect and use")
    delimiter: str = Field(",", description="CSV field separator (static CSV files and CSV members of archives)")
    geo_point_field: str = Field("geo_point_2d", description="Opendatasoft: point field used by extent_bbox (in_bbox)")
    tls_intermediates: list[str] = Field(
        default_factory=list, description="PEM files (under configs/certs/) of intermediate certificates the server "
        "fails to send; verification still chains to a trusted root")
    api_key_env: str | None = Field(
        None, description="Environment variable (from .env) holding the portal key, sent as the apikey header "
        "(Météo-France API portal); never stored in a snapshot")
    wcs_coverages: list[WcsCoverage] = Field(default_factory=list, description="meteofrance_wcs: fields of a run")
    wcs_run_hour: int | None = Field(
        None, description="meteofrance_wcs: use the latest run starting at this UTC hour (any run if omitted)")
    wcs_run: datetime | None = Field(None, description="meteofrance_wcs: a fixed run (backtests); latest if omitted")
    wcs_last_hour: int | None = Field(
        None, description="meteofrance_wcs: stop at the run's last valid time at this UTC hour (11: its last noon)")
    wcs_pad_deg: float = Field(0.02, description="meteofrance_wcs: margin around the territory extent, degrees")
    checksum: Literal["none", "md5_sidecar"] = Field(
        "none", description="http_file: md5_sidecar checks the download against '<final url>.md5' (Geofabrik)")
    vintage: str | None = Field(None, description="Publisher edition pinned by this entry (e.g. COG 2026)")
    period: tuple[date, date] | None = Field(
        None, description="datagouv_series: first and last day of the dated resources to fetch (both included); "
        "bdiff: first and last year of the fire campaigns to export")
    docs_url: str | None = Field(None, description="Publisher page documenting the dataset")
    role: str = ""
    licence: str = "Licence Ouverte 2.0"
    sensitivity: Literal["public", "internal", "restricted"] = "internal"
    refresh: str = "manual"
    id_strategy: str = "fingerprint"
    priority: Literal["P0", "P1", "P2"] = "P0"
    notes: str = ""


class FieldInfo(BaseModel):
    name: str
    type: str


class SourceMetadata(BaseModel):
    title: str
    modified: str | None = None
    licence: str | None = None
    count: int | None = None
    fields: list[FieldInfo]
    has_geometry: bool
    raw: dict[str, Any] = Field(default_factory=dict, repr=False)


class RawSnapshot(BaseModel):
    snapshot_id: str  # <source>@<UTC ts>#<sha256[:12]>
    source_id: str
    path: str
    sha256: str
    url: str
    retrieved_at: datetime
    rows: int | None = None
    metadata: SourceMetadata


class Connector(Protocol):
    def describe(self, spec: SourceSpec) -> SourceMetadata: ...

    def fetch(self, spec: SourceSpec, territory: TerritoryConfig | None, dest: Path, limit: int | None = None) -> tuple[str, int | None]:
        """Stream the (optionally territory-filtered) export to ``dest``; return (url, rows if known).

        Sources in ``extent_bbox`` mode are also given ``window=(lon_min, lat_min, lon_max, lat_max)`` (WGS84)."""
        ...


class Inspector(Protocol):
    """Optional connector method for sources whose schema is only known after download (static files).

    The drift gate then compares the inspected metadata before the snapshot is published."""

    def inspect(self, spec: SourceSpec, path: Path, meta: SourceMetadata) -> SourceMetadata: ...


def load_sources(path: str = "configs/sources.yaml") -> dict[str, SourceSpec]:
    raw = load_yaml(path)
    return {s["id"]: SourceSpec.model_validate(s) for s in raw["sources"]}
