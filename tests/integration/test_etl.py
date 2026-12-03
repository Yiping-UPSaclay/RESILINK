"""ETL: drift gate (pure) and live-portal contracts replayed from recorded cassettes (pytest-recording)."""

from __future__ import annotations

from pathlib import Path

import pytest

from resilink.etl import snapshot as snapmod
from resilink.etl.connectors import DataFairConnector, OpendatasoftConnector
from resilink.etl.contracts import FieldInfo, SourceMetadata, load_sources
from resilink.etl.snapshot import DriftError, diff, fetch_snapshot

WITH_GEOM = SourceMetadata(title="Postes RTE", licence="Licence Ouverte 2.0", has_geometry=True, fields=[
    FieldInfo(name="code_poste", type="text"), FieldInfo(name="nom_poste", type="text"),
    FieldInfo(name="geo_point_2d", type="geo_point_2d"), FieldInfo(name="departement", type="text")])
WITHOUT_GEOM = SourceMetadata(title="Postes RTE", licence="Licence Ouverte 2.0", has_geometry=False, fields=[
    FieldInfo(name="code_poste", type="text"), FieldInfo(name="nom_poste", type="text"),
    FieldInfo(name="departement", type="text"), FieldInfo(name="fonction", type="text")])


def test_drift_detects_geometry_withdrawal_like_rte_june_2026():
    rep = diff("rte.postes", WITH_GEOM, WITHOUT_GEOM)
    assert rep.breaking and rep.geometry_removed
    assert rep.removed_fields == ["geo_point_2d"] and rep.added_fields == ["fonction"]


def test_added_fields_only_is_not_breaking():
    rep = diff("x", WITHOUT_GEOM.model_copy(update={"fields": WITHOUT_GEOM.fields[:3]}), WITHOUT_GEOM)
    assert not rep.breaking and rep.added_fields == ["fonction"]


def test_fetch_gate_blocks_breaking_drift(tmp_path: Path, monkeypatch):
    spec = load_sources()["rte.postes"]

    class Fake:
        def __init__(self, meta: SourceMetadata) -> None:
            self.meta = meta

        def describe(self, spec):
            return self.meta

        def fetch(self, spec, territory, dest, limit=None):
            dest.write_text("code_poste;nom_poste\nA;B\n", encoding="utf-8")
            return "https://example.invalid/export", 1

    monkeypatch.setitem(snapmod.CONNECTORS, "opendatasoft", Fake(WITH_GEOM))
    first, report = fetch_snapshot(spec, root=tmp_path)
    assert report is None and Path(first.path).exists()
    monkeypatch.setitem(snapmod.CONNECTORS, "opendatasoft", Fake(WITHOUT_GEOM))
    with pytest.raises(DriftError) as exc:
        fetch_snapshot(spec, root=tmp_path)
    assert exc.value.report.geometry_removed
    second, report = fetch_snapshot(spec, root=tmp_path, accept_drift=True)  # explicit human decision
    assert report is not None and report.breaking and second.path != first.path


@pytest.mark.network
@pytest.mark.vcr
def test_odre_rte_postes_contract():
    meta = OpendatasoftConnector().describe(load_sources()["rte.postes"])
    assert not meta.has_geometry  # withdrawn for public-safety reasons (verified 2026-11-16)
    assert {f.name for f in meta.fields} >= {"code_poste", "nom_poste", "fonction", "tension", "departement"}


@pytest.mark.network
@pytest.mark.vcr
def test_enedis_datafair_contract():
    meta = DataFairConnector().describe(load_sources()["enedis.poste_electrique"])
    assert meta.has_geometry and meta.count and meta.count > 900_000
    assert {"code_departement", "code_commune", "geometry"} <= {f.name for f in meta.fields}


@pytest.mark.network
@pytest.mark.vcr
def test_geoplateforme_wfs_admin_express_contract():
    from resilink.etl.connectors import WfsConnector

    meta = WfsConnector().describe(load_sources()["ign.admin_express.commune"])
    assert meta.has_geometry and meta.count and meta.count > 34_000  # COG 2026: 34,877 communes (2026-11-26)
    assert {"code_insee", "nom_officiel", "population", "date_du_recensement", "code_insee_du_departement",
            "geometrie"} <= {f.name for f in meta.fields}


@pytest.mark.network
@pytest.mark.vcr
def test_insee_filosofi_page_still_offers_the_registered_file():
    import httpx

    spec = load_sources()["insee.filosofi2021_200m"]
    r = httpx.get(spec.docs_url, follow_redirects=True, timeout=60,
                  headers={"User-Agent": "resilink-lab/0.1 (research; open-data client)"})
    assert r.status_code == 200 and f"/{spec.dataset}" in r.text  # link to the registered download


UA = {"User-Agent": "resilink-lab/0.1 (research; open-data client)"}


@pytest.mark.network
@pytest.mark.vcr
def test_enedis_hta_lines_contract_and_geojson_paging():
    import httpx

    spec = load_sources()["enedis.reseau_hta"]
    meta = DataFairConnector().describe(spec)
    assert meta.has_geometry and meta.count and meta.count > 1_000_000  # national overhead HTA segments
    r = httpx.get(f"{spec.base_url}/data-fair/api/v1/datasets/{spec.dataset}/lines", headers=UA, timeout=60,
                  params={"format": "geojson", "size": 1, "bbox": "5.30000,43.20000,5.50000,43.40000"})
    assert r.json()["total"] > 1 and "next" in r.links  # GeoJSON pages link to the next one in the Link header


@pytest.mark.network
@pytest.mark.vcr
def test_geofabrik_latest_redirects_to_a_dated_extract_with_md5():
    import re

    import httpx

    spec = load_sources()["osm.geofabrik.paca"]
    r = httpx.head(f"{spec.base_url}/{spec.dataset}", headers=UA, follow_redirects=True, timeout=60)
    assert r.status_code == 200 and re.search(r"-\d{6}\.osm\.pbf$", str(r.url))
    md5 = httpx.get(f"{r.url}.md5", headers=UA, timeout=60)
    assert re.fullmatch(r"[0-9a-f]{32}\s+\S+\.osm\.pbf\s*", md5.text)


@pytest.mark.network
@pytest.mark.vcr
def test_arcep_sites_documentation_and_pinned_quarter():
    import httpx

    spec = load_sources()["arcep.sites"]
    doc = httpx.get(spec.docs_url, headers=UA, follow_redirects=True, timeout=60).text
    for field in ("code_op", "id_station_anfr", "insee_com", "site_4g", "site_5g", "id_site_partage"):
        assert f"`{field}`" in doc
    quarter = spec.dataset.rsplit("/", 1)[0]
    index = httpx.get(f"{spec.base_url}/{quarter}/index.html", headers=UA, follow_redirects=True, timeout=60).text
    assert spec.dataset.rsplit("/", 1)[1] in index  # the pinned file is still published


@pytest.mark.network
@pytest.mark.vcr
def test_gas_sources_contracts():
    sources, ods = load_sources(), OpendatasoftConnector()
    natran = ods.describe(sources["natran.trace250"])
    assert natran.has_geometry and natran.count and natran.count > 10_000
    assert {"object_id", "departement"} <= {f.name for f in natran.fields}
    grdf = ods.describe(sources["grdf.network"])
    assert grdf.has_geometry and grdf.count and grdf.count > 3_000_000  # national distribution pipes
    assert {"code_insee_administratif", "etat_serv", "propane", "geo_point_2d"} <= {f.name for f in grdf.fields}
    plants = ods.describe(sources["odre.gas_power_plants"])
    assert {"site", "annee_de_reference", "puissance_installee_mw", "latitude_site", "longitude_site"} <= {
        f.name for f in plants.fields}


@pytest.mark.network
@pytest.mark.vcr
def test_georisques_tri_archives_are_still_offered():
    import httpx

    listing = httpx.get("https://www.georisques.gouv.fr/webappReport/ws/telechargement/tri_2020", headers=UA,
                        params={"anneemin": 2003}, timeout=60).json()["departemental"]
    links = {k[:2]: (v or {}).get("lien") for k, v in listing.items()}
    sources = load_sources()
    for dep in ("13", "30", "34", "83", "84"):
        spec = sources[f"georisques.tri2020_{dep}"]
        assert links[dep] == f"{spec.base_url}/{spec.dataset}"  # the registered archive is the one Géorisques offers
    assert links["04"] is None  # Alpes-de-Haute-Provence has no TRI


@pytest.mark.network
@pytest.mark.vcr
def test_enedis_network_totals_contract_and_csv_paging(tmp_path: Path):
    """No geometry, so Data Fair serves CSV (pages linked in the Link header) with the labels as column names."""
    from resilink.domain.config import TerritoryConfig

    spec = load_sources()["enedis.network_totals"]
    meta = DataFairConnector().describe(spec)
    assert not meta.has_geometry
    assert {"code_departement", "annee", "hta_total_km", "nb_postes_hta_bt"} <= {f.name for f in meta.fields}
    terr = TerritoryConfig(id="bdr", name="Bouches-du-Rhône", selector={"departement": ["13"]})
    _, rows = DataFairConnector().fetch(spec, terr, tmp_path / "data.csv")
    head = (tmp_path / "data.csv").read_text(encoding="utf-8").splitlines()[0]
    assert rows and rows >= 15 and "HTA total (km)" in head and "Nb Postes HTA / BT" in head  # 2011-2025, 2026-11-28


@pytest.mark.network
@pytest.mark.vcr
def test_georisques_catnat_api_contract():
    """CatNat decrees per commune; several communes per request (comma-separated INSEE codes)."""
    import httpx

    from resilink.etl.connectors import GeorisquesApiConnector

    spec = load_sources()["georisques.catnat"]
    meta = GeorisquesApiConnector().describe(spec)
    assert {"code_national_catnat", "code_insee", "date_debut_evt", "date_fin_evt", "libelle_risque_jo",
            "date_publication_jo"} <= {f.name for f in meta.fields}
    r = httpx.get(f"{spec.base_url}/{spec.dataset}", headers=UA, timeout=60,
                  params={"code_insee": "13055,13001", "page_size": 500})
    assert {row["code_insee"] for row in r.json()["data"]} == {"13055", "13001"}


@pytest.mark.network
@pytest.mark.vcr
def test_datagouv_sites_indisponibles_series_contract():
    """ARCEP's daily files: API v2 dataset and per-day resource search (the file itself is not downloaded)."""
    import httpx

    from resilink.etl.connectors import DataGouvSeriesConnector

    spec = load_sources()["arcep.outages_2026_10"]
    meta = DataGouvSeriesConnector().describe(spec)
    assert meta.count and meta.count > 2000 and meta.has_geometry  # one resource per day since 2020-10-08
    r = httpx.get(f"{spec.base_url}/api/2/datasets/{spec.dataset}/resources/", headers=UA, timeout=60,
                  params={"q": "2026-10-21", "page_size": 20})
    hit = [x for x in r.json()["data"] if x["title"] == "2026-10-21.geojson"]
    assert hit and hit[0]["url"].endswith("2026-10-21.geojson") and hit[0]["extras"].get("analysis:checksum")


@pytest.mark.network
@pytest.mark.vcr
def test_effis_wfs_burnt_areas_contract(tmp_path: Path):
    """EFFIS's MapServer: GeoJSON named 'geojson', EPSG:4326 only, latitude-first BBOX (W1, 2026-11-29)."""
    import json

    from resilink.etl.connectors import WfsConnector

    spec = load_sources()["effis.burnt_areas"]
    meta = WfsConnector().describe(spec)
    assert meta.has_geometry and meta.count and meta.count > 1000  # every fire mapped in Europe since 2016
    assert {"id", "FIREDATE", "FINALDATE", "PROVINCE", "COMMUNE", "AREA_HA"} <= {f.name for f in meta.fields}
    dest = tmp_path / "burnt.geojson"
    WfsConnector().fetch(spec, None, dest, limit=2, window=(4.9, 43.3, 5.6, 43.6))  # around the Étang de Berre
    feats = json.loads(dest.read_text(encoding="utf-8"))["features"]
    assert len(feats) == 2 and feats[0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}
    ring = feats[0]["geometry"]["coordinates"][0]
    lon, lat = (ring[0] if feats[0]["geometry"]["type"] == "Polygon" else ring[0][0])[:2]
    assert 4 < lon < 6.5 and 43 < lat < 44  # GeoJSON order: longitude first


def _slim_bdiff_export(response: dict) -> dict:
    """Record the BDIFF export without the two PDFs the site bundles with it (641 kB of documentation), keeping
    Incendies.csv as served; session cookies are dropped as for every cassette."""
    import io
    import zipfile

    response["headers"] = {k: v for k, v in response["headers"].items() if k.lower() != "set-cookie"}
    body = response["body"]["string"]
    if isinstance(body, bytes) and body[:2] == b"PK":
        out = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(body)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("Incendies.csv", src.read("Incendies.csv"))
        response["body"]["string"] = out.getvalue()
        response["headers"] = {k: ([str(len(out.getvalue()))] if k.lower() == "content-length" else v)
                               for k, v in response["headers"].items()}
    return response


@pytest.mark.network
@pytest.mark.vcr(before_record_response=_slim_bdiff_export)
def test_bdiff_export_contract(tmp_path: Path):
    """The BDIFF form's session export (one campaign to keep the cassette small) and its columns (W1)."""
    from datetime import date

    from resilink.etl.adapters.wildfire import BDIFF_COLUMNS
    from resilink.etl.connectors import BdiffConnector
    from resilink.io.paths import load_territory

    spec = load_sources()["bdiff.incendies_13"].model_copy(update={"period": (date(2025, 1, 1), date(2025, 12, 31))})
    conn, dest = BdiffConnector(), tmp_path / "data.zip"
    conn.fetch(spec, load_territory("configs/territories/bdr.yaml"), dest)  # raises if the selection was lost
    meta = conn.inspect(spec, dest, conn.describe(spec))
    assert [f.name for f in meta.fields] == list(BDIFF_COLUMNS)
    assert meta.raw["selection"]["Département(s)"] == "13" and meta.count and meta.count > 20


@pytest.mark.network
@pytest.mark.vcr
def test_alea_subi_archive_is_still_listed_on_data_gouv():
    import httpx

    spec = load_sources()["ddtm13.alea_subi"]
    j = httpx.get("https://www.data.gouv.fr/api/1/datasets/alea-subi-dans-le-departement-des-bouches-du-rhone-1/",
                  headers=UA, timeout=60).json()
    assert f"{spec.base_url}/{spec.dataset}" in {r["url"] for r in j["resources"]}
    assert j["license"] == "lov2"


@pytest.mark.network
@pytest.mark.vcr
def test_meteofrance_fire_weather_files_are_still_listed():
    """data.gouv.fr still lists the hourly station files and the Météo des forêts archives the register names (W3)."""
    import httpx

    sources = load_sources()
    hourly = httpx.get("https://www.data.gouv.fr/api/2/datasets/donnees-climatologiques-de-base-horaires/resources/",
                       params={"q": "13", "page_size": 50}, headers=UA, timeout=60).json()
    listed = {r["url"] for r in hourly["data"]}
    for sid in ("meteofrance.hourly_13_2010_2019", "meteofrance.hourly_13_2020_2024", "meteofrance.hourly_13_latest"):
        assert f"{sources[sid].base_url}/{sources[sid].dataset}" in listed, sid
    mdf = httpx.get("https://www.data.gouv.fr/api/1/datasets/archives-de-la-meteo-des-forets/", headers=UA,
                    timeout=60).json()
    urls = {r["url"] for r in mdf["resources"]}
    for year in (2024, 2025, 2026):
        spec = sources[f"meteofrance.mdf_{year}"]
        assert f"{spec.base_url}/{spec.dataset}" in urls
    assert mdf["license"] == "lov2"


AROME_RUN = "2026-12-03T00:00:00+00:00"  # to re-record, set a 00 UTC run the service still keeps (about four days)


@pytest.mark.network
@pytest.mark.vcr
def test_arome_wcs_still_serves_the_registered_fields():
    """Météo-France's AROME WCS still describes each field of meteofrance.arome_fire for a 00 UTC run reaching 51 h,
    and serves a GeoTIFF the reader takes, in the units the forecast adapter expects (W3b). Recording needs
    METEOFRANCE_API_KEY in the environment; cassettes never keep the key (the apikey header is filtered)."""
    import os
    from datetime import datetime, timedelta

    import httpx
    import numpy as np

    from resilink.etl.adapters.fire_forecast import UNITS
    from resilink.etl.connectors import MeteoFranceWcsConnector as Wcs
    from resilink.etl.geotiff import read_geotiff

    spec = load_sources()["meteofrance.arome_fire"]
    run = datetime.fromisoformat(AROME_RUN)
    headers = {**UA, "apikey": os.environ.get("METEOFRANCE_API_KEY", "replay")}
    bounds = {"temp": (-30, 50), "rh": (0, 101), "ws": (0, 60), "rain": (0, 200)}
    for cov in spec.wcs_coverages:
        cid = Wcs.coverage_id(cov, run)
        d = httpx.get(f"{spec.base_url}/DescribeCoverage", params={"service": "WCS", "version": "2.0.1",
                                                                     "coverageID": cid}, headers=headers, timeout=60)
        assert d.status_code == 200, cid
        times = Wcs.valid_times(d.content, run)
        assert times[-1] - run == timedelta(hours=51), cid
        noon = run + timedelta(hours=11)
        params = [("service", "WCS"), ("version", "2.0.1"), ("coverageid", cid), ("format", "image/tiff"),
                  ("subset", "lat(43.29,43.31)"), ("subset", "long(5.39,5.41)"), ("subset", f"time({noon:%Y-%m-%dT%H:%M:%SZ})")]
        if cov.height is not None:
            params.append(("subset", f"height({cov.height})"))
        g = httpx.get(f"{spec.base_url}/GetCoverage", params=params, headers=headers, timeout=60)
        assert g.status_code == 200, cid
        grid = read_geotiff(g.content)
        assert grid.values.shape == (3, 3) and grid.metadata["GRIB_UNIT"] == UNITS[cov.name], cid
        assert int(grid.metadata["GRIB_VALID_TIME"]) == int(noon.timestamp())
        lo, hi = bounds[cov.name]
        assert np.all((grid.values >= lo) & (grid.values <= hi)), (cid, grid.values)
