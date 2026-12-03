"""Connectors for the portal technologies of the pilot.

Verified 2026-11-16:

* Opendatasoft Explore API v2.1 — ODRÉ (RTE, NaTran, Teréga, registre): ``/api/explore/v2.1/catalog/datasets/{id}``
  and ``.../exports/{format}`` (no record cap on exports). Parquet exports carry geometry as WKB (checked
  2026-11-26 on GRDF's portal, which runs the same API); ``in_bbox`` windows an export on the territory.
* Data Fair — Enedis open data portal (migrated from Opendatasoft; the old v2.1 paths now return 410):
  ``/data-fair/api/v1/datasets/{id}`` (schema, count, licence) and ``.../lines`` (paginated, ``qs`` filter).

Verified 2026-11-26 (real-data track, D1):

* OGC WFS 2.0 — IGN Géoplateforme (``https://data.geopf.fr/wfs/ows``, GeoServer): DescribeFeatureType for the
  schema, ``RESULTTYPE=hits`` for the count, GetFeature as GeoJSON in the territory's metric CRS, paged with
  ``COUNT``/``STARTINDEX`` (server default page 5000) and a stable ``SORTBY``.
* Static files — publisher downloads such as INSEE's zip archives. insee.fr sends no Content-Length,
  Last-Modified, ETag or range support, so the schema is read from the downloaded file (``inspect``) and the
  drift gate runs on it before the snapshot is published.

Verified 2026-11-29 (wildfire, roadmap W1):

* EFFIS WFS (MapServer 7.6, ``https://maps.effis.emergency.copernicus.eu/effis``): GeoJSON is named ``geojson``
  (``application/json`` is refused), only EPSG:4326 can be requested (``wfs_srs``), paging and ``SORTBY`` work.
  The bulk burnt-area download on data.effis.emergency.copernicus.eu answers HEAD but refuses every GET (an
  S3 object encrypted with KMS behind CloudFront), so the WFS is the way in.
* BDIFF (``https://bdiff.agriculture.gouv.fr``): a session-bound search form and its CSV export (``BdiffConnector``).

Verified 2026-12-03 (fire-weather forecast, roadmap W3b):

* Météo-France API portal, AROME WCS 2.0.1 (``MeteoFranceWcsConnector``): one coverage per field and run
  (``T__HEIGHT___2026-12-03T00.00.00Z``, accumulations suffixed ``_PT1H``), runs every 3 hours kept about four days,
  each reaching 51 hours; GetCoverage of a subset as a GeoTIFF (``resilink.etl.geotiff``); key in the ``apikey``
  header; 50 requests a minute.
"""

from __future__ import annotations

import csv
import fnmatch
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import ssl
import time
import zipfile
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import certifi
import httpx

from resilink.domain.config import TerritoryConfig
from resilink.etl.contracts import FieldInfo, SourceMetadata, SourceSpec, WcsCoverage
from resilink.io.http import USER_AGENT
from resilink.io.paths import data_root, resolve

GEO_TYPES = {"geo_shape", "geo_point_2d"}


def _client(intermediates: Sequence[str] = ()) -> httpx.Client:
    """HTTP client of the connectors. ``intermediates``: PEM files completing a chain the server sends incomplete
    (``SourceSpec.tls_intermediates``); the chain must still reach a root of the certifi bundle."""
    verify: ssl.SSLContext | bool = True
    if intermediates:
        verify = ssl.create_default_context(cafile=certifi.where())
        for pem in intermediates:
            verify.load_verify_locations(cafile=str(resolve(pem)))
    return httpx.Client(timeout=120, follow_redirects=True, headers={"User-Agent": USER_AGENT}, verify=verify)


def _departements(territory: TerritoryConfig | None, spec: SourceSpec) -> list[str]:
    if territory is None:
        return []
    key = "departement_names" if spec.territory_value == "name" else "departement"
    return [str(c) for c in territory.selector.get(key, [])]


class OpendatasoftConnector:
    def describe(self, spec: SourceSpec) -> SourceMetadata:
        with _client() as c:
            r = c.get(f"{spec.base_url.rstrip('/')}/api/explore/v2.1/catalog/datasets/{spec.dataset}")
            r.raise_for_status()
            j = r.json()
        meta = j.get("metas", {}).get("default", {})
        fields = [FieldInfo(name=f["name"], type=f["type"]) for f in j.get("fields", [])]
        return SourceMetadata(
            title=meta.get("title", spec.dataset), modified=meta.get("modified"), licence=meta.get("license"),
            count=meta.get("records_count"), fields=fields,
            has_geometry=any(f.type in GEO_TYPES for f in fields), raw={"metas": meta, "fields": j.get("fields", [])},
        )

    def fetch(self, spec: SourceSpec, territory: TerritoryConfig | None, dest: Path,
              limit: int | None = None, window: tuple[float, float, float, float] | None = None) -> tuple[str, int | None]:
        params: dict[str, Any] = {}
        deps = _departements(territory, spec)
        if spec.territory_mode == "field" and deps and spec.territory_field:
            params["where"] = " OR ".join(f'{spec.territory_field}="{d}"' for d in deps)
        elif spec.territory_mode == "extent_bbox":
            if window is None:
                raise ValueError(f"{spec.id}: extent_bbox needs the territory window")
            lon0, lat0, lon1, lat1 = window  # ODSQL in_bbox takes the south-west then north-east corner, lat first
            params["where"] = f"in_bbox({spec.geo_point_field}, {lat0:.5f}, {lon0:.5f}, {lat1:.5f}, {lon1:.5f})"
        if limit:
            params["limit"] = limit
        url = f"{spec.base_url.rstrip('/')}/api/explore/v2.1/catalog/datasets/{spec.dataset}/exports/{spec.format}"
        with _client() as c, c.stream("GET", url, params=params) as r:
            r.raise_for_status()
            with dest.open("wb") as fh:
                for chunk in r.iter_bytes():
                    fh.write(chunk)
            return str(r.url), None


class DataFairConnector:
    PAGE = 10_000

    def describe(self, spec: SourceSpec) -> SourceMetadata:
        with _client() as c:
            r = c.get(f"{spec.base_url.rstrip('/')}/data-fair/api/v1/datasets/{spec.dataset}")
            r.raise_for_status()
            j = r.json()
        fields = [FieldInfo(name=f["key"], type=f.get("type", "")) for f in j.get("schema", [])]
        geo = any(f.get("x-refersTo") == "https://purl.org/geojson/vocab#geometry" for f in j.get("schema", []))
        return SourceMetadata(
            title=j.get("title", spec.dataset), modified=j.get("dataUpdatedAt") or j.get("updatedAt"),
            licence=(j.get("license") or {}).get("title"), count=j.get("count"), fields=fields, has_geometry=geo,
            raw={k: j.get(k) for k in ("title", "updatedAt", "dataUpdatedAt", "count", "license", "bbox")},
        )

    def fetch(self, spec: SourceSpec, territory: TerritoryConfig | None, dest: Path,
              limit: int | None = None, window: tuple[float, float, float, float] | None = None) -> tuple[str, int | None]:
        """Page through ``/lines`` as GeoJSON (WGS84) and write a single FeatureCollection, filtered by département
        (``qs``) or by the territory window (``bbox=lon_min,lat_min,lon_max,lat_max``, verified 2026-11-26).
        Datasets without geometry are exported as CSV (``format: csv``; Data Fair refuses GeoJSON for them)."""
        base = f"{spec.base_url.rstrip('/')}/data-fair/api/v1/datasets/{spec.dataset}/lines"
        params: dict[str, Any] = {"format": spec.format if spec.format == "csv" else "geojson",
                                  "size": min(self.PAGE, limit or self.PAGE)}
        deps = _departements(territory, spec)
        if spec.territory_mode == "extent_bbox":
            if window is None:
                raise ValueError(f"{spec.id}: extent_bbox needs the territory window")
            params["bbox"] = ",".join(f"{v:.5f}" for v in window)
        elif spec.territory_mode == "field" and deps and spec.territory_field:
            params["qs"] = " OR ".join(f'{spec.territory_field}:"{d}"' for d in deps)
        if spec.format == "csv":
            return self._fetch_csv(spec, base, params, dest, limit)
        features: list[dict[str, Any]] = []
        url: str | None = base
        first_url = ""
        total: int | None = None
        with _client() as c:
            while url:
                r = c.get(url, params=params if url == base else None)
                r.raise_for_status()
                first_url = first_url or str(r.url)
                page = r.json()
                total = page.get("total", total)
                features.extend(page.get("features", []))
                # GeoJSON pages carry the next link in the HTTP Link header, JSON pages in the body
                url = page.get("next") or r.links.get("next", {}).get("url")
                if limit and len(features) >= limit:
                    features = features[:limit]
                    break
        if not limit and total is not None and len(features) != total:
            raise ValueError(f"{spec.id}: received {len(features)} features, the portal announced {total}")
        dest.write_text(json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False), encoding="utf-8")
        return first_url, len(features)

    def _fetch_csv(self, spec: SourceSpec, base: str, params: dict[str, Any], dest: Path,
                   limit: int | None) -> tuple[str, int | None]:
        """CSV pages follow the HTTP Link header (verified 2026-11-28); the header row is kept from the first page
        only. The row count is checked against the total of a JSON query with the same filter."""
        rows: list[list[str]] = []
        header: list[str] = []
        url: str | None = base
        first_url = ""
        with _client() as c:
            r = c.get(base, params={**params, "format": "json", "size": 0})
            r.raise_for_status()
            total = r.json().get("total")
            while url:
                r = c.get(url, params=params if url == base else None)
                r.raise_for_status()
                first_url = first_url or str(r.url)
                head, *body = csv.reader(io.StringIO(r.content.decode("utf-8-sig")))
                header = header or head
                rows.extend(row for row in body if row)
                url = r.links.get("next", {}).get("url")
                if limit and len(rows) >= limit:
                    rows = rows[:limit]
                    break
        if not limit and total is not None and len(rows) != total:
            raise ValueError(f"{spec.id}: received {len(rows)} rows, the portal announced {total}")
        out = io.StringIO()
        csv.writer(out, lineterminator="\n").writerows([header, *rows])
        dest.write_bytes(out.getvalue().encode("utf-8"))
        return first_url, len(rows)


XSD = "{http://www.w3.org/2001/XMLSchema}"


def _xsd_fields(xml: bytes) -> list[FieldInfo]:
    """Properties of a WFS DescribeFeatureType answer: the elements of each complex type's sequence."""
    root = ElementTree.fromstring(xml)
    return [FieldInfo(name=el.get("name", ""), type=el.get("type", ""))
            for ctype in root.iter(f"{XSD}complexType") for el in ctype.iter(f"{XSD}element") if el.get("name")]


def _native_key(spec: SourceSpec) -> str | None:
    """``native:<field>`` id strategies name a unique field, used as the stable WFS paging order."""
    return spec.id_strategy.split(":", 1)[1] if spec.id_strategy.startswith("native:") else None


def _in_list(field: str, values: list[str]) -> str:
    return f"{field} IN ({', '.join(repr(v) for v in values)})"


class WfsConnector:
    PAGE = 1000
    VERSION = "2.0.0"

    def _params(self, request: str, **extra: Any) -> dict[str, Any]:
        return {"SERVICE": "WFS", "VERSION": self.VERSION, "REQUEST": request, **extra}

    def describe(self, spec: SourceSpec) -> SourceMetadata:
        with _client() as c:
            r = c.get(spec.base_url, params=self._params("DescribeFeatureType", TYPENAMES=spec.dataset))
            r.raise_for_status()
            fields = _xsd_fields(r.content)
            h = c.get(spec.base_url, params=self._params("GetFeature", TYPENAMES=spec.dataset, RESULTTYPE="hits"))
            h.raise_for_status()
        m = re.search(r'numberMatched="(\d+)"', h.text)
        # WFS gives no licence or modification date per feature type: the licence is the register's, and the
        # edition is pinned by the feature type's name (vintage).
        return SourceMetadata(
            title=spec.dataset, modified=spec.vintage, licence=spec.licence, count=int(m.group(1)) if m else None,
            fields=fields, has_geometry=any(f.type.startswith("gml:") for f in fields),
            raw={"feature_type": spec.dataset, "vintage": spec.vintage},
        )

    def _get_all(self, c: httpx.Client, base_url: str, typename: str, srs: str, *, sort_by: str | None,
                 limit: int | None = None, output_format: str = "application/json",
                 **filters: Any) -> tuple[str, Any, list[dict[str, Any]]]:
        params = self._params("GetFeature", TYPENAMES=typename, OUTPUTFORMAT=output_format, SRSNAME=srs, **filters)
        if sort_by:
            params["SORTBY"] = sort_by
        features: list[dict[str, Any]] = []
        first_url, crs = "", None
        while True:
            page = min(self.PAGE, limit - len(features)) if limit else self.PAGE
            r = c.get(base_url, params={**params, "COUNT": page, "STARTINDEX": len(features)})
            r.raise_for_status()
            j = r.json()
            first_url, crs = first_url or str(r.url), crs or j.get("crs")
            got = j.get("features", [])
            features.extend(got)
            if len(got) < page or (limit and len(features) >= limit):
                return first_url, crs, features

    def fetch(self, spec: SourceSpec, territory: TerritoryConfig | None, dest: Path,
              limit: int | None = None, window: tuple[float, float, float, float] | None = None) -> tuple[str, int | None]:
        from shapely.geometry import shape  # only to size the territory window

        srs = spec.wfs_srs or (territory.crs_metric if territory else "EPSG:2154")
        deps = _departements(territory, spec)
        filters: dict[str, Any] = {}
        with _client() as c:
            if spec.territory_mode == "extent_bbox":
                # servers without the territory's départements (EFFIS): the staged extent's WGS84 bounds, in the
                # axis order WFS 2.0 gives EPSG:4326 (latitude first)
                if window is None:
                    raise ValueError(f"{spec.id}: extent_bbox needs the staged territory extent")
                lon0, lat0, lon1, lat1 = window
                filters["BBOX"] = f"{lat0},{lon0},{lat1},{lon1},urn:ogc:def:crs:EPSG::4326"
            elif spec.territory_mode == "field" and deps and spec.territory_field:
                filters["CQL_FILTER"] = _in_list(spec.territory_field, deps)
            elif spec.territory_mode == "buffer_bbox" and territory is not None:
                if not (spec.territory_layer and spec.territory_field and deps):
                    raise ValueError(f"{spec.id}: buffer_bbox needs territory_layer, territory_field and départements")
                _, _, areas = self._get_all(c, spec.base_url, spec.territory_layer, srs, sort_by=spec.territory_field,
                                            CQL_FILTER=_in_list(spec.territory_field, deps))
                if not areas:
                    raise ValueError(f"{spec.id}: no département {deps} in {spec.territory_layer}")
                b = [shape(f["geometry"]).bounds for f in areas]
                pad = territory.buffer_m
                box = (min(x[0] for x in b) - pad, min(x[1] for x in b) - pad,
                       max(x[2] for x in b) + pad, max(x[3] for x in b) + pad)
                filters["BBOX"] = ",".join(f"{v:.0f}" for v in box) + f",urn:ogc:def:crs:EPSG::{srs.split(':')[-1]}"
            url, crs, features = self._get_all(c, spec.base_url, spec.dataset, srs, sort_by=_native_key(spec),
                                               limit=limit, output_format=spec.wfs_output_format, **filters)
        # MapServer's GeoJSON names no CRS: record the one requested (GeoJSON coordinates are longitude first)
        epsg = srs.split(":")[-1]
        crs = crs or {"type": "name", "properties": {
            "name": "urn:ogc:def:crs:OGC:1.3:CRS84" if epsg == "4326" else f"urn:ogc:def:crs:EPSG::{epsg}"}}
        dest.write_text(json.dumps({"type": "FeatureCollection", "crs": crs, "features": features},
                                   ensure_ascii=False), encoding="utf-8")
        return url, len(features)


class HttpFileConnector:
    """A publisher's static download, stored byte for byte (its sha256 can be checked against anyone's copy)."""

    def _url(self, spec: SourceSpec) -> str:
        return f"{spec.base_url.rstrip('/')}/{spec.dataset.lstrip('/')}"

    def describe(self, spec: SourceSpec) -> SourceMetadata:
        # Nothing can be learnt before downloading (insee.fr answers HEAD without metadata): see `inspect`.
        return SourceMetadata(title=spec.dataset.rsplit("/", 1)[-1], modified=None, licence=spec.licence,
                              fields=[], has_geometry=False, raw={"url": self._url(spec), "inspected": False})

    def fetch(self, spec: SourceSpec, territory: TerritoryConfig | None, dest: Path,
              limit: int | None = None, window: tuple[float, float, float, float] | None = None) -> tuple[str, int | None]:
        md5 = hashlib.md5(usedforsecurity=False)  # publisher checksum, not a security control
        with _client() as c:
            with c.stream("GET", self._url(spec)) as r:
                r.raise_for_status()
                final = str(r.url)  # after redirects, e.g. Geofabrik's dated file
                with dest.open("wb") as fh:
                    for chunk in r.iter_bytes(1 << 20):
                        fh.write(chunk)
                        md5.update(chunk)
            if spec.checksum == "md5_sidecar":
                s = c.get(f"{final}.md5")
                s.raise_for_status()
                expected = s.text.split()[0].strip().lower() if s.text.split() else ""
                if expected != md5.hexdigest():
                    raise ValueError(f"{spec.id}: md5 {md5.hexdigest()} does not match the publisher's {expected!r}")
        return final, None

    def inspect(self, spec: SourceSpec, path: Path, meta: SourceMetadata) -> SourceMetadata:
        """Schema of the download: for a zip of CSV files, the header and row count of each member in
        ``spec.members`` (field names ``<member>/<column>`` when there are several, so a column dropped from one
        file is drift); for a CSV file, its header and row count; for an OSM PBF, the header's required features
        and replication timestamp."""
        if spec.format in ("csv", "csv.gz"):
            with (gzip.open(path, "rb") if spec.format == "csv.gz" else path.open("rb")) as fh:
                header = fh.readline().decode("utf-8", errors="replace").lstrip("﻿").rstrip("\r\n")
                rows = sum(1 for line in fh if line.strip())
            return meta.model_copy(update={
                "fields": [FieldInfo(name=n, type="text") for n in header.split(spec.delimiter)], "count": rows,
                "raw": {**meta.raw, "inspected": True, "bytes": path.stat().st_size, "rows": rows},
            })
        if spec.format == "pbf":
            from resilink.etl.pbf import read_header

            h = read_header(path)
            return meta.model_copy(update={
                "fields": [FieldInfo(name=f, type="pbf_required_feature") for f in h["required_features"]],
                "modified": h.get("replication_timestamp"),
                "raw": {**meta.raw, "inspected": True, "pbf_header": h, "bytes": path.stat().st_size},
            })
        if spec.format != "zip":
            raise ValueError(f"{spec.id}: inspect supports CSV files (plain or gzipped), zip archives and OSM PBF files")
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            chosen = [i for i in infos if not spec.members or any(fnmatch.fnmatch(i.filename, m) for m in spec.members)]
            if chosen and not all(i.filename.lower().endswith(".csv") for i in chosen):
                # an archive of GIS layers: its schema is the list of layer files (a layer that disappears is drift)
                stamps = [datetime(*i.date_time).isoformat() for i in chosen]
                return meta.model_copy(update={
                    "fields": [FieldInfo(name=i.filename, type="member") for i in sorted(chosen, key=lambda i: i.filename)],
                    "count": len(chosen), "modified": max(stamps, default=None),
                    "raw": {**meta.raw, "inspected": True, "members": len(infos), "bytes": path.stat().st_size},
                })
            missing = [m for m in spec.members if not any(fnmatch.fnmatch(i.filename, m) for i in infos)]
            if missing:
                raise ValueError(f"{spec.id}: archive lacks members {missing} (has {[i.filename for i in infos]})")
            fields: dict[str, FieldInfo] = {}
            rows: dict[str, int] = {}
            for info in chosen:
                with z.open(info) as fh:
                    text = io.TextIOWrapper(fh, encoding="utf-8", newline="")
                    header = text.readline().rstrip("\r\n")
                    rows[info.filename] = sum(1 for line in text if line.strip())
                for name in header.split(spec.delimiter):
                    key = f"{info.filename}/{name}" if len(chosen) > 1 else name
                    fields.setdefault(key, FieldInfo(name=key, type="text"))
            stamps = [datetime(*i.date_time).isoformat() for i in chosen]
        return meta.model_copy(update={
            "fields": list(fields.values()), "count": sum(rows.values()), "modified": max(stamps, default=None),
            "raw": {**meta.raw, "inspected": True, "members": {i.filename: i.file_size for i in infos}, "rows": rows},
        })


class GeorisquesApiConnector:
    """Géorisques API v1 (``<base_url>/<dataset>``, e.g. ``gaspar/catnat``) asked for the territory's communes,
    ``BATCH`` comma-separated INSEE codes per request, every page (verified 2026-11-28). Written as CSV with the API's
    field names. The national GASPAR file lags the API by weeks (the decree published on 28 October 2026 was missing
    from the file of 2 November), hence the API."""

    BATCH = 20
    PAGE = 500
    PROBE = "75056"  # describe: one known commune (Paris) shows the record fields

    def _get(self, c: httpx.Client, spec: SourceSpec, codes: list[str], page: int) -> httpx.Response:
        r = c.get(f"{spec.base_url.rstrip('/')}/{spec.dataset.strip('/')}",
                  params={"code_insee": ",".join(codes), "page": page, "page_size": self.PAGE})
        r.raise_for_status()
        return r

    def describe(self, spec: SourceSpec) -> SourceMetadata:
        with _client() as c:
            rows = self._get(c, spec, [self.PROBE], 1).json().get("data") or []
        fields = [FieldInfo(name=k, type=type(v).__name__) for k, v in rows[0].items()] if rows else []
        return SourceMetadata(title=spec.dataset, modified=None, licence=spec.licence, count=None, fields=fields,
                              has_geometry=False, raw={"probe": self.PROBE})

    def fetch(self, spec: SourceSpec, territory: TerritoryConfig | None, dest: Path, limit: int | None = None,
              window: tuple[float, float, float, float] | None = None,
              communes: list[str] | None = None) -> tuple[str, int | None]:
        if not communes:
            raise ValueError(f"{spec.id}: territory_mode 'communes' needs the staged communes of the territory")
        rows: list[dict[str, Any]] = []
        first_url = ""
        with _client() as c:
            for i in range(0, len(communes), self.BATCH):
                codes, page, announced, got = communes[i:i + self.BATCH], 1, 0, 0
                while True:
                    r = self._get(c, spec, codes, page)
                    first_url = first_url or str(r.url)
                    j = r.json()
                    announced = j.get("results") or announced
                    data = j.get("data") or []
                    rows.extend(data)
                    got += len(data)
                    if page >= (j.get("total_pages") or 1):
                        break
                    page += 1
                if got != announced:
                    raise ValueError(f"{spec.id}: received {got} records for {codes[0]}..., the API announced {announced}")
                if limit and len(rows) >= limit:
                    rows = rows[:limit]
                    break
        keys = sorted({k for r in rows for k in r})
        rows.sort(key=lambda r: tuple(str(r.get(k, "")) for k in keys))
        out = io.StringIO()
        w = csv.DictWriter(out, fieldnames=keys, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
        dest.write_bytes(out.getvalue().encode("utf-8"))
        return first_url, len(rows)


class DataGouvSeriesConnector:
    """A dated series of one data.gouv.fr dataset, one resource per day titled ``YYYY-MM-DD.geojson`` (ARCEP's
    unavailable mobile sites, verified 2026-11-28: daily since 2020-10-08). API v2: the dataset (9 kB, where v1 lists
    all 2,500 resources in 4.6 MB) and, per day, a resource search by title. The days of ``spec.period`` are merged
    into one FeatureCollection, each feature tagged with its day (property ``jour``). A day the publisher did not post
    is listed in the foreign member ``resilink.missing_days``, never filled in; a file whose SHA-1 differs from the
    one data.gouv.fr computed when it was posted is listed in ``resilink.checksum_changed``."""

    TITLE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.geojson$")

    def _api(self, spec: SourceSpec) -> str:
        return f"{spec.base_url.rstrip('/')}/api/2/datasets/{spec.dataset}"

    def describe(self, spec: SourceSpec) -> SourceMetadata:
        with _client() as c:
            r = c.get(f"{self._api(spec)}/")
            r.raise_for_status()
            j = r.json()
        return SourceMetadata(title=j.get("title", spec.dataset), modified=j.get("last_update"), licence=j.get("license"),
                              count=(j.get("resources") or {}).get("total"), fields=[], has_geometry=True,
                              raw={"inspected": False})

    def fetch(self, spec: SourceSpec, territory: TerritoryConfig | None, dest: Path, limit: int | None = None,
              window: tuple[float, float, float, float] | None = None) -> tuple[str, int | None]:
        if spec.period is None:
            raise ValueError(f"{spec.id}: datagouv_series needs a period")
        start, end = spec.period
        features: list[dict[str, Any]] = []
        missing: list[str] = []
        changed: list[str] = []
        with _client() as c:
            day = start
            while day <= end:
                key = day.isoformat()
                r = c.get(f"{self._api(spec)}/resources/", params={"q": key, "page_size": 20})
                r.raise_for_status()
                hits = [x for x in r.json().get("data", []) if x.get("title") == f"{key}.geojson"]
                if not hits:
                    missing.append(key)
                else:
                    res = hits[0]
                    f = c.get(res["url"])
                    f.raise_for_status()
                    posted = (res.get("extras") or {}).get("analysis:checksum")
                    if posted and hashlib.sha1(f.content, usedforsecurity=False).hexdigest() != posted:
                        changed.append(key)
                    for feat in f.json().get("features", []):
                        feat["properties"] = {**(feat.get("properties") or {}), "jour": key}
                        features.append(feat)
                day += timedelta(days=1)
                if limit and len(features) >= limit:
                    break
        dest.write_text(json.dumps({"type": "FeatureCollection", "features": features, "resilink": {
            "period": [start.isoformat(), end.isoformat()], "missing_days": missing, "checksum_changed": changed}},
            ensure_ascii=False), encoding="utf-8")
        return f"{spec.base_url.rstrip('/')}/datasets/{spec.dataset}/", len(features)

    def inspect(self, spec: SourceSpec, path: Path, meta: SourceMetadata) -> SourceMetadata:
        """Fields are the properties seen in the downloaded days (a property that disappears is drift)."""
        j = json.loads(path.read_text(encoding="utf-8"))
        keys = sorted({k for f in j["features"] for k in (f.get("properties") or {})})
        return meta.model_copy(update={
            "fields": [FieldInfo(name=k, type="property") for k in keys], "count": len(j["features"]),
            "raw": {**meta.raw, "inspected": True, **j.get("resilink", {}), "bytes": path.stat().st_size},
        })


class LocalFileConnector:
    """A file delivered by an operator under agreement (roadmap OPX). It is read from ``data/imports/`` (git-ignored,
    never committed) and stored byte for byte as a raw snapshot, so an import gets the same provenance and drift gate
    as open data: a field missing from the next delivery fails the fetch."""

    def _path(self, spec: SourceSpec) -> Path:
        base = (data_root() / "imports").resolve()
        path = (base / spec.dataset).resolve()
        if base not in path.parents:
            raise ValueError(f"{spec.id}: a local_file dataset is a path under data/imports/, got {spec.dataset!r}")
        return path

    def describe(self, spec: SourceSpec) -> SourceMetadata:
        return SourceMetadata(title=Path(spec.dataset).name, modified=None, licence=spec.licence, fields=[],
                              has_geometry=False, raw={"path": f"imports/{spec.dataset}", "inspected": False})

    def fetch(self, spec: SourceSpec, territory: TerritoryConfig | None, dest: Path,
              limit: int | None = None, window: tuple[float, float, float, float] | None = None) -> tuple[str, int | None]:
        src = self._path(spec)
        if not src.is_file():
            raise FileNotFoundError(f"{spec.id}: put the delivered file at data/imports/{spec.dataset}")
        shutil.copyfile(src, dest)
        return f"file:imports/{spec.dataset}", None  # a path inside the lab's data, never a personal one

    def inspect(self, spec: SourceSpec, path: Path, meta: SourceMetadata) -> SourceMetadata:
        """Schema of the delivered layer (fields and types, geometry type, CRS, feature count)."""
        import pyogrio

        info = pyogrio.read_info(path, layer=spec.layer)
        fields = [FieldInfo(name=str(n), type=str(t)) for n, t in zip(info["fields"], info["dtypes"], strict=True)]
        return meta.model_copy(update={
            "fields": fields, "count": int(info["features"]), "has_geometry": info.get("geometry_type") is not None,
            "raw": {**meta.raw, "inspected": True, "layer": spec.layer, "crs": info.get("crs"),
                    "geometry_type": info.get("geometry_type"), "bytes": path.stat().st_size},
        })


BDIFF_MEMBER = "Incendies.csv"
BDIFF_HEADER_START = "Année;"


def bdiff_lines(path: Path) -> tuple[list[str], list[str]]:
    """The export's preamble (the lines stating the selection) and its table (header first)."""
    with zipfile.ZipFile(path) as z:
        text = z.read(BDIFF_MEMBER).decode("utf-8-sig")
    lines = text.splitlines()
    head = next((i for i, ln in enumerate(lines) if ln.startswith(BDIFF_HEADER_START)), None)
    if head is None:
        raise ValueError(f"{path.name}: no table header starting with {BDIFF_HEADER_START!r} in {BDIFF_MEMBER}")
    return lines[:head], [ln for ln in lines[head:] if ln.strip()]


def bdiff_selection(preamble: list[str]) -> dict[str, str]:
    """The ``"Critères de sélection =>"`` line as {criterion: value}, plus the announced count under ``count``."""
    out: dict[str, str] = {}
    for line in preamble:
        cells = [c.strip().strip('"') for c in line.split(";")]
        if cells and cells[0].startswith("Critères de sélection"):
            out.update(dict(tuple(x.strip() for x in c.split(" : ", 1)) for c in cells[1:] if " : " in c))
        m = re.search(r"Nombre d'incendies suivant les critères de sélection : (\d+)", line)
        if m:
            out["count"] = m.group(1)
    return out


class BdiffConnector:
    """BDIFF, the national forest-fire database (Ministry of Agriculture, operated by IGN; verified 2026-11-29). The
    search form (GET ``<base_url>/<dataset>`` with ``if[...]`` parameters) keeps the selection in the session and
    ``<dataset>/zip`` exports it: ``Incendies.csv``, preceded by lines that state the selection and the number of
    fires. A lost session silently exports the default selection (all of France, last campaign), so the export is
    checked against the request. ``period`` gives the campaigns (years); the territory's départements filter."""

    def _url(self, spec: SourceSpec) -> str:
        return f"{spec.base_url.rstrip('/')}/{spec.dataset.strip('/')}"

    def describe(self, spec: SourceSpec) -> SourceMetadata:
        # the form publishes no schema: the columns are read from the export (``inspect``) and gated there
        return SourceMetadata(title=f"BDIFF {spec.dataset}", modified=None, licence=spec.licence, fields=[],
                              has_geometry=False, raw={"url": self._url(spec), "inspected": False})

    def fetch(self, spec: SourceSpec, territory: TerritoryConfig | None, dest: Path,
              limit: int | None = None, window: tuple[float, float, float, float] | None = None) -> tuple[str, int | None]:
        if spec.period is None:
            raise ValueError(f"{spec.id}: a bdiff source needs a period (first and last campaign)")
        first, last = spec.period[0].year, spec.period[1].year
        deps = _departements(territory, spec)
        params = {"if[periodeAnnees][anneeDeb]": str(first), "if[periodeAnnees][anneeFin]": str(last)}
        if deps:
            params["if[deprts][value]"] = ",".join(deps)
        with _client(spec.tls_intermediates) as c:  # one client: the selection lives in its session cookie
            r = c.get(self._url(spec), params=params)
            r.raise_for_status()
            z = c.get(f"{self._url(spec)}/zip")
            z.raise_for_status()
        dest.write_bytes(z.content)
        sel = bdiff_selection(bdiff_lines(dest)[0])
        years = re.findall(r"\d{4}", sel.get("Période de répétition de la sélection", ""))
        got_deps = sorted(re.findall(r"\d[\dAB]", sel.get("Département(s)", "")))
        if years != [str(first), str(last)] or got_deps != sorted(deps):
            raise ValueError(f"{spec.id}: the export's selection {sel} is not the one requested "
                             f"(campaigns {first}-{last}, départements {deps}); the session was probably lost")
        return str(r.url), None

    def inspect(self, spec: SourceSpec, path: Path, meta: SourceMetadata) -> SourceMetadata:
        """Columns and row count of the export; the count must match the one the export announces."""
        preamble, table = bdiff_lines(path)
        sel = bdiff_selection(preamble)
        rows = len(table) - 1
        if "count" in sel and int(sel["count"]) != rows:
            raise ValueError(f"{spec.id}: the export announces {sel['count']} fires but holds {rows} rows")
        return meta.model_copy(update={
            "fields": [FieldInfo(name=n.strip('"'), type="text") for n in table[0].split(";")], "count": rows,
            "raw": {**meta.raw, "inspected": True, "selection": sel, "bytes": path.stat().st_size},
        })


def _utcnow() -> datetime:
    return datetime.now(UTC)


GML = "{http://www.opengis.net/gml/3.2}"
RGRID = "{http://www.opengis.net/gml/3.3/rgrid}"


class MeteoFranceWcsConnector:
    """A model run from Météo-France's API portal WCS (AROME, verified 2026-12-03), as GeoTIFF grids of the territory.

    The run is the latest one starting at ``wcs_run_hour`` (or ``wcs_run``) that describes every field of
    ``wcs_coverages``. For each field, DescribeCoverage gives the valid times (seconds after the run); those at the
    field's ``utc_hours``, up to the run's last valid time at ``wcs_last_hour``, are fetched with GetCoverage over the
    territory extent and kept byte for byte in a zip with a manifest (run, coverage ids, units, times). Each grid's GRIB
    keys must name the run and the valid time requested. The key comes from the environment (``api_key_env``) and is
    sent in the ``apikey`` header only; requests are paced under the portal's 50 a minute, and refused ones (429) are
    retried after a pause."""

    LOOKBACK_DAYS = 4
    MIN_INTERVAL_S = 60 / 48
    RETRIES = 5

    def __init__(self) -> None:
        self._last = 0.0

    @staticmethod
    def coverage_id(cov: WcsCoverage, run: datetime) -> str:
        return f"{cov.coverage}___{run:%Y-%m-%dT%H.%M.%SZ}" + (f"_{cov.accumulation}" if cov.accumulation else "")

    @staticmethod
    def _headers(spec: SourceSpec) -> dict[str, str]:
        key = os.environ.get(spec.api_key_env or "", "")
        if not key:
            raise ValueError(f"{spec.id}: set {spec.api_key_env} (the Météo-France API portal key) in .env")
        return {"apikey": key}

    def _get(self, c: httpx.Client, url: str, params: Any, headers: dict[str, str]) -> httpx.Response:
        for attempt in range(self.RETRIES):
            wait = self._last + self.MIN_INTERVAL_S - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            r = c.get(url, params=params, headers=headers)
            self._last = time.monotonic()
            if r.status_code != 429 and r.status_code < 500:
                return r
            if self.MIN_INTERVAL_S:
                time.sleep(float(r.headers.get("Retry-After", 5 * 2**attempt)))
        return r

    def _runs(self, spec: SourceSpec) -> list[datetime]:
        if spec.wcs_run is not None:
            run = spec.wcs_run if spec.wcs_run.tzinfo else spec.wcs_run.replace(tzinfo=UTC)
            return [run.astimezone(UTC)]
        now = _utcnow()
        if spec.wcs_run_hour is None:  # every run (one each 3 hours), latest first
            last = now.replace(minute=0, second=0, microsecond=0, hour=now.hour - now.hour % 3)
            return [last - timedelta(hours=3 * k) for k in range(8 * self.LOOKBACK_DAYS)]
        last = now.replace(hour=spec.wcs_run_hour, minute=0, second=0, microsecond=0)
        if last > now:
            last -= timedelta(days=1)
        return [last - timedelta(days=k) for k in range(self.LOOKBACK_DAYS)]

    @staticmethod
    def valid_times(xml: bytes, run: datetime) -> list[datetime]:
        """Valid times of a described coverage: the time axis's coefficients are seconds after the run."""
        root = ElementTree.fromstring(xml)
        for axis in root.iter(f"{RGRID}GeneralGridAxis"):
            if (axis.findtext(f"{RGRID}gridAxesSpanned") or "").strip() == "time":
                secs = [int(float(v)) for v in (axis.findtext(f"{RGRID}coefficients") or "").split()]
                times = [run + timedelta(seconds=v) for v in secs]
                begin = root.findtext(f".//{GML}beginPosition")
                if times and begin and datetime.fromisoformat(begin.replace("Z", "+00:00")) != times[0]:
                    raise ValueError(f"time axis starts at {times[0]:%Y-%m-%dT%H:%MZ}, the coverage at {begin}")
                return times
        raise ValueError("no time axis in the coverage description")

    def describe(self, spec: SourceSpec) -> SourceMetadata:
        # which run exists is only known when fetching: the fields and their units are read from the snapshot
        return SourceMetadata(title=f"{spec.provider} {spec.dataset}", modified=None, licence=spec.licence, fields=[],
                              has_geometry=False, raw={"service": spec.base_url, "inspected": False})

    def fetch(self, spec: SourceSpec, territory: TerritoryConfig | None, dest: Path,
              limit: int | None = None, window: tuple[float, float, float, float] | None = None) -> tuple[str, int | None]:
        if window is None:
            raise ValueError(f"{spec.id}: meteofrance_wcs needs the staged territory extent (territory_mode extent_bbox)")
        if not spec.wcs_coverages:
            raise ValueError(f"{spec.id}: no wcs_coverages")
        headers = self._headers(spec)
        pad = spec.wcs_pad_deg
        lon0, lat0, lon1, lat1 = window[0] - pad, window[1] - pad, window[2] + pad, window[3] + pad
        base = spec.base_url.rstrip("/")
        with _client(spec.tls_intermediates) as c:
            described: dict[str, list[datetime]] = {}
            for run in self._runs(spec):
                described = {}
                for cov in spec.wcs_coverages:
                    r = self._get(c, f"{base}/DescribeCoverage", {"service": "WCS", "version": "2.0.1",
                                                                   "coverageID": self.coverage_id(cov, run)}, headers)
                    if r.status_code in (401, 403):
                        raise ValueError(f"{spec.id}: the portal refused the key ({r.status_code}); is the API in it?")
                    if r.status_code != 200 or b"CoverageDescription" not in r.content:
                        break
                    described[cov.name] = self.valid_times(r.content, run)
                if len(described) == len(spec.wcs_coverages):
                    break
            else:
                raise ValueError(f"{spec.id}: no run described by the service in the last {self.LOOKBACK_DAYS} days")
            horizon = min(max(ts) for ts in described.values())
            end = horizon
            if spec.wcs_last_hour is not None:
                hours = [run + timedelta(hours=h) for h in range(int((horizon - run).total_seconds() // 3600) + 1)]
                at = [t for t in hours if t.hour == spec.wcs_last_hour and t > run]
                if not at:
                    raise ValueError(f"{spec.id}: run {run:%Y-%m-%dT%H:%MZ} reaches no {spec.wcs_last_hour}:00 UTC")
                end = at[-1]
            manifest: dict[str, Any] = {"service": base, "run": f"{run:%Y-%m-%dT%H:%M:%SZ}",
                                        "bbox": [round(v, 5) for v in (lon0, lat0, lon1, lat1)], "coverages": {}}
            grids = 0
            first_url = ""
            with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as z:
                for cov in spec.wcs_coverages:
                    cid = self.coverage_id(cov, run)
                    times = [t for t in described[cov.name] if run < t <= end
                             and (cov.utc_hours is None or t.hour in cov.utc_hours)]
                    if limit:
                        times = times[:limit]
                    unit = None
                    for t in times:
                        params = [("service", "WCS"), ("version", "2.0.1"), ("coverageid", cid), ("format", "image/tiff"),
                                  ("subset", f"lat({lat0:.4f},{lat1:.4f})"), ("subset", f"long({lon0:.4f},{lon1:.4f})"),
                                  ("subset", f"time({t:%Y-%m-%dT%H:%M:%SZ})")]
                        if cov.height is not None:
                            params.append(("subset", f"height({cov.height})"))
                        r = self._get(c, f"{base}/GetCoverage", params, headers)
                        r.raise_for_status()
                        first_url = first_url or str(r.url.copy_remove_param("subset"))
                        meta = self._check_grid(spec, r.content, run, t, cid)
                        unit = unit or meta.get("GRIB_UNIT")
                        z.writestr(f"{cov.name}/{t:%Y%m%dT%H%MZ}.tif", r.content)
                        grids += 1
                    manifest["coverages"][cov.name] = {
                        "coverage_id": cid, "height": cov.height, "accumulation": cov.accumulation, "unit": unit,
                        "times": [f"{t:%Y-%m-%dT%H:%M:%SZ}" for t in times]}
                z.writestr("manifest.json", json.dumps(manifest, indent=1, ensure_ascii=False))
        return first_url, grids

    @staticmethod
    def _check_grid(spec: SourceSpec, content: bytes, run: datetime, t: datetime, cid: str) -> dict[str, str]:
        from resilink.etl.geotiff import read_geotiff

        try:
            grid = read_geotiff(content)
        except ValueError as e:
            raise ValueError(f"{spec.id}: {cid} at {t:%Y-%m-%dT%H:%MZ} is not a grid ({e}): "
                             f"{content[:200]!r}") from e
        m = grid.metadata
        for key, want in (("GRIB_REF_TIME", run), ("GRIB_VALID_TIME", t)):
            if key in m and int(m[key].split()[0]) != int(want.timestamp()):
                raise ValueError(f"{spec.id}: {cid} returned {key} {m[key]}, not {want:%Y-%m-%dT%H:%MZ}")
        return m

    def inspect(self, spec: SourceSpec, path: Path, meta: SourceMetadata) -> SourceMetadata:
        """Fields are the coverages with their units as served (a unit that changes is drift); every grid listed in
        the manifest must be in the archive and readable."""
        from resilink.etl.geotiff import read_geotiff

        with zipfile.ZipFile(path) as z:
            manifest = json.loads(z.read("manifest.json"))
            names = set(z.namelist())
            for name, cov in manifest["coverages"].items():
                for ts in cov["times"]:
                    member = f"{name}/{datetime.fromisoformat(ts.replace('Z', '+00:00')):%Y%m%dT%H%MZ}.tif"
                    if member not in names:
                        raise ValueError(f"{spec.id}: {member} is listed but missing")
                    read_geotiff(z.read(member))
        covs = manifest["coverages"]
        return meta.model_copy(update={
            "fields": [FieldInfo(name=n, type=str(covs[n]["unit"])) for n in sorted(covs)],
            "count": sum(len(c["times"]) for c in covs.values()), "modified": manifest["run"],
            "raw": {**meta.raw, "inspected": True, "run": manifest["run"], "bbox": manifest["bbox"],
                    "times": {n: [covs[n]["times"][0], covs[n]["times"][-1]] if covs[n]["times"] else [] for n in covs},
                    "bytes": path.stat().st_size},
        })


CONNECTORS: dict[str, Any] = {"opendatasoft": OpendatasoftConnector(), "datafair": DataFairConnector(),
                              "wfs": WfsConnector(), "http_file": HttpFileConnector(),
                              "georisques_api": GeorisquesApiConnector(), "datagouv_series": DataGouvSeriesConnector(),
                              "local_file": LocalFileConnector(), "bdiff": BdiffConnector(),
                              "meteofrance_wcs": MeteoFranceWcsConnector()}
