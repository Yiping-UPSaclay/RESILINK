"""Offline fixtures for the real-data track: a small territory east of Marseille and a mock of every portal the
connectors talk to (Géoplateforme WFS, insee.fr, Enedis Data Fair, ODRÉ, Geofabrik), served through httpx."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pytest
import shapely
from pyproj import Transformer
from shapely.geometry import box, mapping

from resilink.domain.config import TerritoryConfig
from resilink.etl import connectors as conn_mod
from resilink.etl.contracts import load_sources
from resilink.etl.snapshot import fetch_snapshot
from tests.osm_pbf_writer import write_pbf

TERR = TerritoryConfig(id="tst", name="Test", selector={"departement": ["13"], "cog_year": 2026}, buffer_m=2000.0,
                       crs_metric="EPSG:2154", grid={"id": "insee200m", "crs": "EPSG:3035", "size_m": 200})
X0, Y0 = 890_000.0, 6_240_000.0  # Lambert-93, east of Marseille
DEPT = box(X0, Y0, X0 + 10_000, Y0 + 10_000)
DEPTS = {"13": ("Bouches-du-Rhône", "93", DEPT), "84": ("Vaucluse", "93", box(X0 + 10_000, Y0, X0 + 30_000, Y0 + 10_000)),
         "05": ("Hautes-Alpes", "93", box(X0 + 60_000, Y0, X0 + 70_000, Y0 + 10_000))}  # 05: outside the buffer
COMMUNES = {  # code: (département, population, geometry)
    "13001": ("13", 1000, box(X0, Y0, X0 + 5_000, Y0 + 10_000)),
    "13002": ("13", 2000, box(X0 + 5_000, Y0, X0 + 10_000, Y0 + 10_000)),
    "84001": ("84", 500, box(X0 + 10_000, Y0, X0 + 15_000, Y0 + 10_000)),  # meets the 2 km buffer
    "84002": ("84", 700, box(X0 + 20_000, Y0, X0 + 25_000, Y0 + 10_000)),  # 10 km away: dropped
}
XSD = """<?xml version="1.0" encoding="UTF-8"?>
<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:gml="http://www.opengis.net/gml/3.2"
  xmlns:x="urn:x" targetNamespace="urn:x"><xsd:complexType name="communeType"><xsd:complexContent>
  <xsd:extension base="gml:AbstractFeatureType"><xsd:sequence>
  <xsd:element name="code_insee" nillable="true" type="xsd:string"/>
  <xsd:element name="population" nillable="true" type="xsd:int"/>
  <xsd:element name="geometrie" nillable="true" type="gml:MultiSurfacePropertyType"/>
  </xsd:sequence></xsd:extension></xsd:complexContent></xsd:complexType>
  <xsd:element name="commune" substitutionGroup="gml:AbstractFeature" type="x:communeType"/></xsd:schema>"""
CRS_2154 = {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::2154"}}
HEADER = "idcar_200m,idcar_1km,idcar_nat,i_est_200,i_est_1km,lcog_geo,ind,men,ind_80p"
TO_WGS84 = Transformer.from_crs(2154, 4326, always_xy=True)


def lonlat(x: float, y: float) -> tuple[float, float]:
    lon, lat = TO_WGS84.transform(x, y)
    return round(lon, 7), round(lat, 7)


def wfs_features() -> tuple[list[dict], list[dict]]:
    deps = [{"type": "Feature", "geometry": mapping(g), "properties": {
        "code_insee": code, "nom_officiel": name, "code_insee_de_la_region": reg}}
        for code, (name, reg, g) in DEPTS.items()]
    communes = [{"type": "Feature", "geometry": mapping(geom), "properties": {
        "code_insee": code, "nom_officiel": f"Commune {code}", "statut": "Commune simple", "population": pop,
        "date_du_recensement": "2023-01-01Z", "code_insee_du_departement": dep}}
        for code, (dep, pop, geom) in COMMUNES.items()]
    return deps, communes


def cells_csv(drop_column: str | None = None) -> str:
    """Inhabited 200 m cells (EPSG:3035) over the fixture area; lcog_geo = commune holding the centre."""
    to3035 = Transformer.from_crs(2154, 3035, always_xy=True)
    to2154 = Transformer.from_crs(3035, 2154, always_xy=True)
    xs, ys = to3035.transform([X0 - 3_000, X0 + 16_000], [Y0 - 3_000, Y0 + 13_000])
    rows = []
    for e in range(int(min(xs)) // 200 * 200, int(max(xs)), 200):
        for n in range(int(min(ys)) // 200 * 200, int(max(ys)), 200):
            cx, cy = to2154.transform(e + 100, n + 100)
            code = next((c for c, (_, _, g) in COMMUNES.items() if g.contains(shapely.Point(cx, cy))), "84002")
            rows.append([f"CRS3035RES200mN{n}E{e}", f"CRS3035RES1000mN{n // 1000 * 1000}E{e // 1000 * 1000}",
                         f"CRS3035RES2000mN{n // 2000 * 2000}E{e // 2000 * 2000}", str((e // 200) % 2), "0", code,
                         "1", "0.4", "0.1"])
    cols = HEADER.split(",")
    keep = [i for i, c in enumerate(cols) if c != drop_column]
    return "\n".join([",".join(cols[i] for i in keep)] + [",".join(r[i] for i in keep) for r in rows]) + "\n"


def cells_zip(drop_column: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("carreaux_200m_met.csv", cells_csv(drop_column))
        z.writestr("carreaux_200m_mart.csv", HEADER + "\nCRS5490RES200mN1592600E728800,x,x,1,1,97226,1,0.6,0\n")
        z.writestr("carreaux_200m_reun.csv", HEADER + "\nCRS2975RES200mN7634200E359400,x,x,1,1,97412,19,6.9,0\n")
    return buf.getvalue()


# ------------------------------------------------------------------------------------------------ electricity
def _point(fid: str, x: float, y: float, commune: str) -> dict:
    return {"type": "Feature", "id": fid, "geometry": {"type": "Point", "coordinates": list(lonlat(x, y))},
            "properties": {"_id": fid, "code_commune": commune, "code_departement": commune[:2]}}


def _line(fid: str, xy: list[tuple[float, float]], commune: str) -> dict:
    return {"type": "Feature", "id": fid, "geometry": {"type": "LineString", "coordinates": [list(lonlat(*p)) for p in xy]},
            "properties": {"_id": fid, "code_commune": commune, "code_departement": commune[:2]}}


ENEDIS = {
    "poste-electrique": [
        _point("s-core", X0 + 2_000, Y0 + 2_000, "13001"),
        _point("s-core-dup", X0 + 2_000.2, Y0 + 2_000.3, "13001"),  # same position at 1 m: one substation
        _point("s-buffer", X0 + 11_000, Y0 + 5_000, "84001"),
        _point("s-out", X0 + 22_000, Y0 + 5_000, "84002"),  # outside the buffer
    ],
    "reseau-hta": [
        _line("a-core", [(X0 + 1_000, Y0 + 1_000), (X0 + 1_500, Y0 + 1_000)], "13001"),
        _line("a-out", [(X0 + 22_000, Y0 + 1_000), (X0 + 23_000, Y0 + 1_000)], "84002"),
    ],
    "reseau-souterrain-hta": [
        _line("u-core", [(X0 + 3_000, Y0 + 3_000), (X0 + 3_000, Y0 + 3_400)], "13001"),
    ],
}
ENEDIS_SCHEMA = [{"key": k, "type": "string"} for k in ("_id", "code_commune", "code_departement")] + [
    {"key": "geometry", "type": "string", "x-refersTo": "https://purl.org/geojson/vocab#geometry"}]
TOTALS = "donnees-relatives-aux-lignes-et-aux-postes"
TOTALS_HEADER = ('"Maille géographique","departement_region_enedis","Code Département","Code Région","Année",'
                 '"HTA souterrain (km)","HTA aérien nu (km)","HTA aérien Tors (km)","HTA total (km)","Nb Postes HTA / BT"')
TOTALS_ROWS = ['"Département","BOUCHES-DU-RHONE","13",,"2024",2.0,0.5,0.0,2.5,3',
               '"Département","BOUCHES-DU-RHONE","13",,"2025",2.1,0.5,0.0,2.6,3',
               '"Département","VAUCLUSE","84",,"2025",9.0,9.0,0.0,18.0,40',
               '"Région","PACA",,"93","2025",99.0,99.0,0.0,198.0,400']
TOTALS_SCHEMA = [{"key": k, "type": "string"} for k in ("maille_geographique", "code_departement", "annee")]
RTE_CSV = ("﻿code_poste;nom_poste;fonction;etat;tension;departement\n"
           "AAAAA;ALPHA;Poste de transformation;EN EXPLOITATION;225kV;Bouches-du-Rhône\n"
           "BBBBB;BRAVO;Poste de transformation;EN EXPLOITATION;63kV;Vaucluse\n"
           "CCCCC;CHARLIE;Poste de transformation;EN EXPLOITATION;400kV;Savoie\n"
           "DDDDD;DELTA;Point de piquage;EN EXPLOITATION;<45kV;BOUCHES-DU-RHONE\n"
           "EEEEE;ECHO;Poste de transformation;EN EXPLOITATION;63kV;Bouches-du-Rhône\n")
RTE_FIELDS = [{"name": n, "type": "text"} for n in ("code_poste", "nom_poste", "fonction", "etat", "tension", "departement")]

ARCEP_HEADER = ("code_op;nom_op;num_site;id_site_partage;id_station_anfr;x;y;latitude;longitude;nom_reg;nom_dep;"
                "insee_dep;nom_com;insee_com;site_2g;site_3g;site_4g;site_5g;mes_4g_trim;site_ZB;site_DCC;"
                "site_strategique;site_capa_240mbps;date_ouverturecommerciale_5g;site_5g_700_m_hz;site_5g_800_m_hz;"
                "site_5g_1800_m_hz;site_5g_2100_m_hz;site_5g_3500_m_hz")


def arcep_csv() -> bytes:
    """The 2026 T2 file's defects in miniature: cp1252 commune names in UTF-8 lines, codes stripped of their leading
    zeros, a decimal-comma x, a spreadsheet-damaged site number, a missing ANFR id."""
    def row(op: str, name: str, num: str, shared: str, anfr: str, x: float, y: float, dep: str, com: str,
            g5: str = "1", x_text: str | None = None) -> bytes:
        lon, lat = lonlat(x, y)
        head = (f"{op};{name};{num};{shared};{anfr};{x_text or int(x)};{int(y)};{str(lat).replace('.', ',')};"
                f"{str(lon).replace('.', ',')};Provence-Alpes-Côte d'Azur;Dép;{dep};").encode()
        tail = f";{com};0;1;1;{g5};0;0;0;0;1;2024-01-02T00:00:00Z;1;0;0;0;1".encode()
        return head + "Rémens".encode("cp1252") + tail  # the commune name is cp1252 inside a UTF-8 line

    rows = [
        row("20801", "Orange", "00000064H3", "", "132290004", X0 + 2_000, Y0 + 3_000, "13", "13001",
            x_text=f"{int(X0 + 2_000)},4"),
        row("20810", "SFR", "S1", "MUT1", "132290005", X0 + 2_000, Y0 + 3_000, "13", "13001"),  # same mast
        row("20815", "Free Mobile", "F1", "", "842290001", X0 + 11_000, Y0 + 4_000, "84", "84001", g5="0"),
        row("20820", "Bouygues Telecom", "B1", "", "42290001", X0 + 11_500, Y0 + 4_000, "4", "4112"),
        row("20801", "Orange", "1,03E+05", "", "132290009", X0 + 6_000, Y0 + 6_000, "13", "13002"),
        row("20815", "Free Mobile", "F2", "", "", X0 + 7_000, Y0 + 2_000, "13", "13002"),  # no ANFR id
        row("20801", "Orange", "O9", "", "132290010", X0 + 40_000, Y0 + 5_000, "84", "84002"),  # outside
    ]
    return ARCEP_HEADER.encode() + b"\n" + b"\n".join(rows) + b"\n"


def osm_pbfs(tmp: Path) -> dict[str, bytes]:
    """Two overlapping extracts: the 225 kV line (way 10) is in both and must be kept once."""
    def node(i: int, x: float, y: float, tags: dict | None = None) -> tuple[int, float, float, dict]:
        lon, lat = lonlat(x, y)
        return (i, lat, lon, tags or {})

    shared = [node(1, X0 + 1_000, Y0 + 5_000), node(2, X0 + 9_000, Y0 + 5_000)]
    paca_nodes = [
        *shared,
        node(3, X0 + 2_000, Y0 + 8_000), node(4, X0 + 4_000, Y0 + 8_000),  # 20 kV minor line: dropped
        node(5, X0 + 5_000, Y0 + 1_000), node(6, X0 + 5_000, Y0 + 2_000),  # power=line, no voltage: kept
        node(7, X0 + 6_000, Y0 + 6_000, {"power": "substation", "voltage": "225000;63000", "ref:FR:RTE": "AAAAA",
                                         "name": "Alpha", "substation": "transmission"}),
        node(8, X0 + 7_000, Y0 + 9_000, {"power": "substation", "voltage": "20000;400",
                                         "substation": "minor_distribution"}),  # dropped
        node(20, X0 + 11_000, Y0 + 2_000), node(21, X0 + 11_100, Y0 + 2_000), node(22, X0 + 11_100, Y0 + 2_100),
        node(23, X0 + 11_000, Y0 + 2_100),  # 63 kV substation polygon in the buffer
        node(40, X0 + 3_000, Y0 + 7_000, {"telecom": "exchange", "operator": "Orange", "name": "Central A"}),
        node(46, X0 + 3_500, Y0 + 7_000, {"telecom": "connection_point"}),  # not an exchange: ignored
        node(42, X0 + 10_500, Y0 + 8_000), node(43, X0 + 10_560, Y0 + 8_000), node(44, X0 + 10_560, Y0 + 8_050),
        node(45, X0 + 10_500, Y0 + 8_050),  # data centre polygon in the buffer
        node(47, X0 + 50_000, Y0 + 5_000, {"telecom": "exchange", "operator": "Orange"}),  # outside the buffer
        # gas
        node(60, X0 + 1_000, Y0 + 9_000), node(61, X0 + 9_000, Y0 + 9_000),  # NaTran pipeline in the core
        node(62, X0 + 2_000, Y0 + 9_500, {"pipeline": "substation", "substance": "gas", "name": "Poste A"}),
        node(63, X0 + 2_500, Y0 + 9_500, {"pipeline": "substation", "substance": "ethylene"}),  # not gas: dropped
        node(64, X0 + 3_000, Y0 + 9_500, {"pipeline": "substation", "operator": "NaTran"}),  # no substance, gas operator
        node(70, X0 + 4_000, Y0 + 500), node(71, X0 + 4_040, Y0 + 500), node(72, X0 + 4_040, Y0 + 540),
        node(73, X0 + 4_000, Y0 + 540),  # station mapped as an industrial area: still a station
        node(80, X0 + 8_000, Y0 + 500), node(81, X0 + 8_500, Y0 + 500), node(82, X0 + 8_500, Y0 + 800),
        node(83, X0 + 8_000, Y0 + 800),  # LNG terminal area
    ]
    paca_ways = [(10, [1, 2], {"power": "line", "voltage": "225000", "circuits": "2"}),
                 (11, [3, 4], {"power": "minor_line", "voltage": "20000"}),
                 (12, [5, 6], {"power": "line"}),
                 (13, [20, 21, 22, 23, 20], {"power": "substation", "voltage": "63000", "ref:FR:RTE": "BBBBB"}),
                 (41, [42, 43, 44, 45, 42], {"telecom": "data_center", "operator": "DC Co"}),
                 (65, [60, 61], {"man_made": "pipeline", "substance": "gas", "operator": "NaTran", "diameter": "600"}),
                 (74, [70, 71, 72, 73, 70], {"pipeline": "substation", "substance": "gas", "landuse": "industrial",
                                             "name": "Poste de Livraison B", "substation": "distribution"}),
                 (84, [80, 81, 82, 83, 80], {"landuse": "industrial", "industrial": "port", "operator": "Elengy",
                                             "name": "Terminal méthanier de Test"})]
    lr_nodes = [*shared, node(30, X0 + 40000, Y0 + 5000), node(31, X0 + 45000, Y0 + 5000)]
    lr_ways = [(10, [1, 2], {"power": "line", "voltage": "225000", "circuits": "2"}),
               (14, [30, 31], {"power": "line", "voltage": "400000"})]  # outside the buffer
    return {"paca": write_pbf(tmp / "paca.pbf", paca_nodes, paca_ways).read_bytes(),
            "languedoc-roussillon": write_pbf(tmp / "lr.pbf", lr_nodes, lr_ways).read_bytes()}


def ods_parquet(rows: list[dict], geoms: list) -> bytes:
    """An Opendatasoft Parquet export: geometry as WKB (WGS84) in ``geo_shape``, a WKB point in ``geo_point_2d``."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    def wgs84(g):
        return shapely.transform(g, lambda xy: np.column_stack(TO_WGS84.transform(xy[:, 0], xy[:, 1])))

    shapes = [wgs84(g) for g in geoms]
    cols = {"geo_shape": pa.array([shapely.to_wkb(g) for g in shapes], pa.binary()),
            "geo_point_2d": pa.array([shapely.to_wkb(g.representative_point()) for g in shapes], pa.binary())}
    for key in rows[0]:
        cols[key] = pa.array([r[key] for r in rows])
    buf = io.BytesIO()
    pq.write_table(pa.table(cols), buf)
    return buf.getvalue()


def natran_parquet() -> bytes:
    lines = [shapely.LineString([(X0 + 1_000, Y0 + 9_100), (X0 + 9_000, Y0 + 9_100)]),  # in the core
             shapely.LineString([(X0 + 40_000, Y0), (X0 + 45_000, Y0)])]  # outside the buffer
    return ods_parquet([{"object_id": 1, "nom_region": "PACA", "departement": "Bouches-du-Rhône"},
                        {"object_id": 2, "nom_region": "PACA", "departement": "Vaucluse"}], lines)


def grdf_parquet() -> bytes:
    lines = [shapely.LineString([(X0 + 1_000, Y0 + 1_000), (X0 + 1_200, Y0 + 1_000)]),  # 13001, in the core
             shapely.LineString([(X0 + 11_000, Y0 + 1_000), (X0 + 11_300, Y0 + 1_000)]),  # 84001, buffer
             shapely.LineString([(X0 + 40_000, Y0 + 1_000), (X0 + 40_300, Y0 + 1_000)])]  # outside the buffer
    rows = [{"etat_serv": "En service", "propane": None, "code_insee_administratif": c} for c in ("13001", "84001", "84002")]
    return ods_parquet(rows, lines)


PLANTS_CSV = ("annee_de_reference;site;statut;puissance_installee_mw;longitude_site;latitude_site;operateur;"
              "date_de_mise_en_service;point_geo;status\n"
              "2024;Plant A;En service;400.0;{lon};{lat};EDF;2010;;In service\n"
              "2025;Plant A;En service;430.0;{lon};{lat};EDF;2010;;In service\n"
              "2025;Far plant;En service;300.0;2.85;48.37;EDF;2010;;In service\n")


def plants_csv() -> bytes:
    lon, lat = lonlat(X0 + 5_000, Y0 + 5_000)
    return PLANTS_CSV.format(lon=lon, lat=lat).encode("utf-8")


ODS_FIELDS = {
    "postes-electriques-rte": RTE_FIELDS,
    "trace-du-reseau-grt-250": [{"name": n, "type": t} for n, t in (
        ("geo_shape", "geo_shape"), ("geo_point_2d", "geo_point_2d"), ("object_id", "int"), ("nom_region", "text"),
        ("departement", "text"))],
    "prod-elec-gaz-naturel-fr": [{"name": n, "type": "text"} for n in PLANTS_CSV.split("\n")[0].split(";")],
    "cartographie-du-reseau-grdf-en-service": [{"name": n, "type": t} for n, t in (
        ("geo_point_2d", "geo_point_2d"), ("geo_shape", "geo_shape"), ("etat_serv", "text"), ("propane", "text"),
        ("code_insee_administratif", "text"))],
}


def _tri_layers() -> dict[str, list[tuple[str, str, list[dict], list]]]:
    """TRI shapefile layers per département archive: (TRI, layer suffix, records, geometries). FRD_TRI_SHARED is copied
    whole into the 13 and 30 archives, as Géorisques does for TRIs spanning départements."""
    def depth(lo: float, hi: float, i: int) -> dict:
        return {"id": str(i), "ht_min": lo, "ht_max": hi, "scenario": "x", "typ_inond": "01"}

    bowtie = shapely.Polygon([(X0 + 1_200, Y0 + 1_200), (X0 + 1_400, Y0 + 1_400), (X0 + 1_400, Y0 + 1_200),
                              (X0 + 1_200, Y0 + 1_400)])  # self-crossing: invalid
    test = [
        ("FRD_TRI_TEST", "inondable_01_01for", [{"id": "e1"}], [box(X0 + 1_000, Y0 + 1_000, X0 + 2_000, Y0 + 2_000)]),
        ("FRD_TRI_TEST", "iso_ht_01_01for", [depth(0.5, 1.0, 1), depth(0.5, 1.0, 2)],
         [box(X0 + 1_000, Y0 + 1_000, X0 + 2_000, Y0 + 2_000), bowtie]),
        ("FRD_TRI_TEST", "inondable_01_02moy", [{"id": "e2"}], [box(X0 + 1_000, Y0 + 1_000, X0 + 4_000, Y0 + 3_000)]),
        ("FRD_TRI_TEST", "iso_ht_01_02moy", [depth(0.0, 0.5, 3), depth(2.0, 9999.0, 4)],
         [box(X0 + 1_000, Y0 + 1_000, X0 + 2_500, Y0 + 3_000), box(X0 + 2_500, Y0 + 1_000, X0 + 4_000, Y0 + 3_000)]),
        ("FRD_TRI_TEST", "inondable_01_04fai", [{"id": "e3"}], [box(X0 + 1_000, Y0 + 1_000, X0 + 6_000, Y0 + 4_000)]),
        ("FRD_TRI_TEST", "iso_ht_01_04fai", [depth(1.0, 2.0, 5)], [box(X0 + 1_000, Y0 + 1_000, X0 + 3_500, Y0 + 4_000)]),
        ("FRD_TRI_TEST", "tri", [{"id": "t1", "nom": "Test", "hab_perm": 1000}], [box(X0, Y0, X0 + 7_000, Y0 + 5_000)]),
    ]
    shared = [
        ("FRD_TRI_SHARED", "inondable_03_02moy", [{"id": "e9"}], [box(X0 + 11_000, Y0 + 1_000, X0 + 11_500, Y0 + 1_500)]),
        ("FRD_TRI_SHARED", "iso_ht_03_02moy", [depth(0.0, 0.5, 9)], [box(X0 + 11_000, Y0 + 1_000, X0 + 11_500, Y0 + 1_500)]),
        ("FRD_TRI_SHARED", "tri", [{"id": "t2", "nom": "Shared", "hab_perm": 50}],
         [box(X0 + 10_500, Y0 + 500, X0 + 12_000, Y0 + 2_000)]),
    ]
    far = [("FRD_TRI_FAR", "iso_ht_01_02moy", [depth(0.0, 0.5, 20)], [box(X0 + 60_000, Y0, X0 + 61_000, Y0 + 1_000)]),
           ("FRD_TRI_FAR", "tri", [{"id": "t3", "nom": "Far", "hab_perm": 10}], [box(X0 + 59_000, Y0, X0 + 62_000, Y0 + 2_000)])]
    return {"13": test + shared, "30": shared, "34": far, "83": far, "84": far}


def tri_zip(tmp: Path, dep: str) -> bytes:
    """A département archive laid out like Géorisques' (tri_2020_sig_di_<dep>/<TRI>/n_tri_<x>_<layer>_s_0<dep>.shp)."""
    import geopandas as gpd

    root = tmp / f"tri_{dep}"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for tri, suffix, records, geoms in _tri_layers()[dep]:
            stem = f"n_tri_{tri.removeprefix('FRD_TRI_').lower()}_{suffix}_s_0{dep}"
            folder = root / tri
            folder.mkdir(parents=True, exist_ok=True)
            gpd.GeoDataFrame(records, geometry=geoms, crs="EPSG:2154").to_file(folder / f"{stem}.shp")
            for f in sorted(folder.glob(f"{stem}.*")):
                z.write(f, f"tri_2020_sig_di_{dep}/{tri}/{f.name}")
    return buf.getvalue()


# ------------------------------------------------------------------------------------------- observed events (P1e)
CATNAT_ROWS = [  # Géorisques API v1 gaspar/catnat records
    {"code_national_catnat": "INTE2628736A", "date_debut_evt": "18/10/2026", "date_fin_evt": "19/10/2026",
     "date_publication_arrete": "26/10/2026", "date_publication_jo": "28/10/2026",
     "libelle_risque_jo": "Inondations et/ou Coulées de Boue", "code_insee": "13001", "libelle_commune": "Commune 13001"},
    {"code_national_catnat": "INTE0000771A", "date_debut_evt": "01/01/1992", "date_fin_evt": "30/06/1993",
     "date_publication_arrete": "27/12/2000", "date_publication_jo": "29/12/2000",
     "libelle_risque_jo": "Sécheresse", "code_insee": "13002", "libelle_commune": "Commune 13002"},
    {"code_national_catnat": "INTE9900001A", "date_debut_evt": "01/01/1999", "date_fin_evt": "02/01/1999",
     "date_publication_arrete": "01/02/1999", "date_publication_jo": "03/02/1999",
     "libelle_risque_jo": "Inondations et/ou Coulées de Boue", "code_insee": "84001", "libelle_commune": "Commune 84001"},
    {"code_national_catnat": "INTE0000117A", "date_debut_evt": "20/10/1999", "date_fin_evt": "21/10/1999",
     "date_publication_arrete": "03/03/2000", "date_publication_jo": "19/03/2000",  # Paris: the describe probe
     "libelle_risque_jo": "Inondations et/ou Coulées de Boue", "code_insee": "75056", "libelle_commune": "Paris"},
]


def _outage(op: str, dep: str, anfr: str | None, x: float, y: float, reason: str = "INT") -> dict:
    lon, lat = lonlat(x, y)
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": {
        "operateur": op, "departement": dep, "code_postal": None, "code_insee": "13001", "commune": "C",
        "station_anfr": anfr, "voix": "HS", "data": "HS", "raison": reason, "detail": None,
        "debut": "2026-10-14 06:00:00", "fin": "2026-10-16"}}


OUTAGE_DAYS = {  # ARCEP's daily unavailable sites: trailing space in recent codes, "Free", one id missing
    "2026-10-13": [_outage("Orange", "13 ", "132290004", X0 + 2_000, Y0 + 3_000)],
    "2026-10-14": [_outage("Orange", "13 ", "132290004", X0 + 2_000, Y0 + 3_000),
                   _outage("Free", "13 ", "132290006", X0 + 7_000, Y0 + 2_000),
                   _outage("SFR", "13 ", None, X0 + 6_000, Y0 + 6_000, reason="MAINT"),
                   _outage("Free", "84 ", "842290001", X0 + 11_000, Y0 + 4_000)],  # another département
    "2026-10-15": [_outage("Bouygues Telecom", "13", "42290001", X0 + 2_500, Y0 + 3_000)],
}


EFFIS_XSD = """<?xml version="1.0" encoding="UTF-8"?>
<schema xmlns="http://www.w3.org/2001/XMLSchema" xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:ms="http://mapserver.gis.umn.edu/mapserver"
  targetNamespace="http://mapserver.gis.umn.edu/mapserver"><complexType name="modis.ba.polyType"><complexContent>
  <extension base="gml:AbstractFeatureType"><sequence>
  <element name="msGeometry" type="gml:GeometryPropertyType" minOccurs="0" maxOccurs="1"/>
  """ + "".join(f'<element name="{f}" minOccurs="0" type="string"/>' for f in (
    "id", "FIREDATE", "FINALDATE", "LASTUPDATE", "COUNTRY", "PROVINCE", "COMMUNE", "AREA_HA", "CLASS")) + """
  </sequence></extension></complexContent></complexType></schema>"""
# EFFIS burnt areas (id, start, end, Lambert-93 box, commune, province): served in WGS84 without a CRS member
EFFIS_FIRES = [
    ("101", "2020-07-10 14:00:00", "2020-07-11 09:30:00", (X0 + 1000, Y0 + 1000, X0 + 3000, Y0 + 2000), "Commune 13001",
     "Bouches-du-Rhône"),  # 200 ha inside the core
    ("102", "2024-08-02 13:00:00", "2024-08-02 20:00:00", (X0 + 9500, Y0 + 5000, X0 + 10500, Y0 + 5500), "Commune 84001",
     "Vaucluse"),  # straddles the core's edge: half in the buffer
    ("103", "2023-07-01 12:00:00", "2023-07-01 18:00:00", (X0 - 1900, Y0 - 1900, X0 - 1800, Y0 - 1800), "Corner",
     "Bouches-du-Rhône"),  # in the buffer's bounding box but beyond its rounded corner: dropped
]
BDIFF_ROWS = [  # (campaign, number, insee, alert, area m2, cause): 60 and 200 ha in the past, 180 ha in 2020
    (1975, 11, "13001", "1975-07-01 14:00:00", 600_000, "Malveillance"),
    (1990, 12, "13002", "1990-08-01 15:30:00", 2_000_000, ""),
    (2020, 13, "13001", "2020-07-10 14:05:00", 1_800_000, "Involontaire (travaux)"),
    (2024, 14, "13002", "2024-08-02 13:10:00", 1_000, "Accidentelle"),
]
BDIFF_HEADER = ('Année;Numéro;Département;"Code INSEE";"Nom de la commune";"Date de première alerte";'
                '"Surface parcourue (m2)";"Surface forêt (m2)";"Surface maquis garrigues (m2)";'
                '"Autres surfaces naturelles hors forêt (m2)";"Surfaces agricoles (m2)";"Autres surfaces (m2)";'
                '"Surface autres terres boisées (m2)";"Surfaces non boisées naturelles (m2)";'
                '"Surfaces non boisées artificialisées (m2)";"Surfaces non boisées (m2)";"Précision des surfaces";'
                '"Type de peuplement";Nature;"Décès ou bâtiments touchés";"Nombre de décès";'
                '"Nombre de bâtiments totalement détruits";"Nombre de bâtiments partiellement détruits";'
                '"Précision de la donnée"')
ALEA = [(1, 1.0, "Très faible à nul", (X0, Y0, X0 + 2000, Y0 + 2000)), (2, 4.0, "Fort", (X0 + 2000, Y0, X0 + 4000, Y0 + 2000)),
        (3, 6.0, "Exceptionnel", (X0 + 4000, Y0, X0 + 5000, Y0 + 1000))]


def effis_features() -> list[dict]:
    feats = []
    for fid, start, end, (x0, y0, x1, y1), commune, province in EFFIS_FIRES:
        ring = [lonlat(x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))]
        feats.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]}, "properties": {
            "id": fid, "FIREDATE": start, "FINALDATE": end, "LASTUPDATE": end, "COUNTRY": "FR", "PROVINCE": province,
            "COMMUNE": commune, "AREA_HA": str(round((x1 - x0) * (y1 - y0) / 1e4)), "CLASS": "FireSeason"}})
    return feats


def bdiff_zip(selection: tuple[str, str, str] | None) -> bytes:
    """The export for a selection (départements, first and last campaign); None = the site's default selection."""
    deps, first, last = selection or ("", "2025", "2025")
    rows = [r for r in BDIFF_ROWS if int(first) <= r[0] <= int(last) and (not deps or r[2][:2] in deps.split(","))]
    where = f'"Département(s) : {deps}"' if deps else '"France entière"'
    lines = [f'"Nombre d\'incendies suivant les critères de sélection : {len(rows)}"',
             f'"Critères de sélection =>";"Date de première alerte, jusqu\'à : {last}-12-31 23:59:00";'
             f'"Période de répétition de la sélection : {first},{last}";{where};"Type de feu : F"', BDIFF_HEADER]
    for camp, num, insee, alert, m2, cause in rows:
        lines.append(f'{camp};{num};"{insee[:2]}";"{insee}";"Commune {insee}";"{alert}";{m2};{m2 // 2};{m2 // 2};0;;;;;;;'
                     f';"1";"{cause}";;;;;""')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Incendies.csv", "\n".join(lines) + "\n")
    return buf.getvalue()


def alea_zip(tmp: Path, wrong_label: bool = False) -> bytes:
    import geopandas as gpd

    d = tmp / "alea_src" / "dataset"
    d.mkdir(parents=True, exist_ok=True)
    gdf = gpd.GeoDataFrame({"id": [a[0] for a in ALEA], "gridcode": [a[1] for a in ALEA],
                            "subi": ["Elevé" if wrong_label and a[0] == 2 else a[2] for a in ALEA],
                            "geometry": [box(*a[3]) for a in ALEA]}, crs="EPSG:2154")
    gdf.to_file(d / "L_ALEA_SUBI_013.shp", engine="pyogrio")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for f in sorted(d.iterdir()):
            z.write(f, f"dataset/{f.name}")
    return buf.getvalue()


HOURLY_HEADER = "NUM_POSTE;NOM_USUEL;LAT;LON;ALTI;AAAAMMJJHH;RR1;QRR1;FF;QFF;T;QT;U;QU"
# Météo-France stations: A inside the core, B in the buffer (Lambert-93 offsets); weather around the fire of 2020-07-10
STATIONS = {"13000001": ("STATION A", X0 + 5000, Y0 + 5000), "84000002": ("STATION B", X0 + 11_000, Y0 + 5000)}
RAIN_HOUR = "2020070903"  # 5 mm at station A, in the 24 h to noon of 2020-07-09
MDF_FORMATS = {2024: (",", "nom_dep", False), 2025: (",", "dep_nom", False), 2026: (";", "nom_dep", True)}


def mf_hourly(name: str) -> bytes:
    """Hourly observations of the two stations from 2020-07-07 12:00 to 2020-07-12 11:00 UTC: the 2020-2024 file up
    to 2020-07-11 23:00, the latest file (refreshed daily) after that, the 2010-2019 file only its header."""
    lines = [HOURLY_HEADER]
    span = {"2020-2024": ("2020-07-07 12:00", "2020-07-11 23:00"), "latest": ("2020-07-12 00:00", "2020-07-12 11:00")}
    part = next((v for k, v in span.items() if k in name), None)
    if part:
        for sid, (sname, x, y) in STATIONS.items():
            lon, lat = lonlat(x, y)
            for t in pd.date_range(*part, freq="h"):
                stamp = t.strftime("%Y%m%d%H")
                rain = "5.0" if sid == "13000001" and stamp == RAIN_HOUR else "0.0"
                temp = 30.0 if t.hour == 11 else 22.0
                lines.append(f"{sid};{sname};{lat:.6f};{lon:.6f};100;{stamp};{rain};1;6.0;1;{temp};1;30;1")
    return gzip.compress(("\n".join(lines) + "\n").encode("utf-8"))


def mdf_csv_gz(year: int) -> bytes:
    """A season of Météo des forêts levels in that year's format: three issues, départements 13 and 84."""
    sep, name_col, padded = MDF_FORMATS[year]
    lines = [sep.join(["date", "num_dep", "niveau_j1", "niveau_j2", name_col])]
    for day, (l13, l84) in enumerate([(2, 1), (3, 2), (4, 3)], start=1):
        stamp = f"{year}-06-0{day}T14:50:07Z"
        for dep, lvl, label in (("13", l13, "Bouches-du-Rhône"), ("84", l84, "Vaucluse")):
            lines.append(sep.join([stamp, dep if padded else str(int(dep)), str(lvl), str(lvl), label]))
    return gzip.compress(("\n".join(lines) + "\n").encode("utf-8"))


# AROME through the Météo-France WCS (W3b): runs at 00 UTC reaching 51 h; noon weather as observed at the stations
# (30 °C, 30 %, 6 m/s) and 3 mm of rain in the hour to 20:00 UTC on 2020-07-12, in the window of 2020-07-13
AROME_RUNS = ("2020-07-11T00.00.00Z", "2020-07-12T00.00.00Z")
AROME_NOW = "2020-07-12T05:00:00+00:00"
AROME_RAIN_HOUR = "2020-07-12T20:00:00Z"
AROME_VALUES = {"T__HEIGHT": ("[C]", 30.0), "HU__HEIGHT": ("[%]", 30.0), "FF__HEIGHT": ("[m/s]", 6.0),
                "PRECIP__GROUND": ("[kg/(m^2*s)]", 0.0)}
WCS_NS = ('xmlns:wcs="http://www.opengis.net/wcs/2.0" xmlns:gml="http://www.opengis.net/gml/3.2" '
          'xmlns:gmlrgrid="http://www.opengis.net/gml/3.3/rgrid"')


def arome_description(cid: str) -> str:
    rest = cid.split("___")[1]
    run = pd.Timestamp(rest[:20].replace(".", ":"))
    first = 3600 if rest.endswith("_PT1H") else 0
    secs = list(range(first, 51 * 3600 + 1, 3600))
    begin = run + pd.Timedelta(seconds=first)
    axis = ('<gmlrgrid:GeneralGridAxis><gmlrgrid:coefficients>{}</gmlrgrid:coefficients>'
            '<gmlrgrid:gridAxesSpanned>{}</gmlrgrid:gridAxesSpanned></gmlrgrid:GeneralGridAxis>')
    return (f'<wcs:CoverageDescriptions {WCS_NS}><wcs:CoverageDescription gml:id="{cid}"><gml:boundedBy>'
            f'<gml:EnvelopeWithTimePeriod><gml:beginPosition>{begin:%Y-%m-%dT%H:%M:%SZ}</gml:beginPosition>'
            f'</gml:EnvelopeWithTimePeriod></gml:boundedBy><gml:domainSet><gmlrgrid:ReferenceableGridByVectors>'
            f'<gmlrgrid:generalGridAxis>{axis.format("", "long")}</gmlrgrid:generalGridAxis>'
            f'<gmlrgrid:generalGridAxis>{axis.format(" ".join(map(str, secs)), "time")}</gmlrgrid:generalGridAxis>'
            f'</gmlrgrid:ReferenceableGridByVectors></gml:domainSet></wcs:CoverageDescription>'
            f'</wcs:CoverageDescriptions>')


def arome_grid(cid: str, subsets: dict[str, str], unit: str | None = None) -> bytes:
    from resilink.etl.geotiff import write_geotiff

    family, rest = cid.split("___")
    run = pd.Timestamp(rest[:20].replace(".", ":"))
    valid = pd.Timestamp(subsets["time"])
    lat0, lat1 = (float(v) for v in subsets["lat"].split(","))
    lon0, lon1 = (float(v) for v in subsets["long"].split(","))
    lons = np.arange(np.ceil(lon0 * 100), np.floor(lon1 * 100) + 1) / 100
    lats = np.arange(np.floor(lat1 * 100), np.ceil(lat0 * 100) - 1, -1) / 100
    default_unit, value = AROME_VALUES[family]
    if family == "PRECIP__GROUND" and valid == pd.Timestamp(AROME_RAIN_HOUR):
        value = 3.0
    meta = {"GRIB_UNIT": unit or default_unit, "GRIB_REF_TIME": str(int(run.timestamp())),
            "GRIB_VALID_TIME": str(int(valid.timestamp()))}
    return write_geotiff(np.full((len(lats), len(lons)), value), float(lons[0]), float(lats[0]), 0.01, meta)


class Portal:
    """Answers the connectors' requests; ``seen`` records query parameters, ``files`` the static downloads."""

    def __init__(self, tmp: Path) -> None:
        self.seen: list[dict[str, str]] = []
        self.zip = cells_zip()
        self.pbf = osm_pbfs(tmp)
        self.md5_override: str | None = None
        self.deps, self.communes = wfs_features()
        self.tmp = tmp
        self.bdiff_session: tuple[str, str, str] | None = None
        self.bdiff_lose_session = False
        self.alea_wrong_label = False
        self.arome_runs = set(AROME_RUNS)
        self.arome_units: dict[str, str] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, q = request.url.path, dict(request.url.params)
        self.seen.append({"path": path, **q})
        if path.endswith("/effis"):
            return self._effis(q)
        if "/public/arome/" in path:
            return self._arome(request, path)
        if path == "/incendies":  # BDIFF search form: the selection lives in the session
            self.bdiff_session = (q.get("if[deprts][value]", ""), q["if[periodeAnnees][anneeDeb]"],
                                  q["if[periodeAnnees][anneeFin]"])
            return httpx.Response(200, text="<form name=\"if\"></form>", headers={"Set-Cookie": "PHPSESSID=s1; Path=/"})
        if path == "/incendies/zip":
            known = "PHPSESSID=s1" in request.headers.get("cookie", "") and not self.bdiff_lose_session
            return httpx.Response(200, content=bdiff_zip(self.bdiff_session if known else None))
        if path == "/atomArchive/GetResource":
            return httpx.Response(200, content=alea_zip(self.tmp, self.alea_wrong_label))
        if path.startswith("/data/synchro_ftp/BASE/HOR/"):
            return httpx.Response(200, content=mf_hourly(path.rsplit("/", 1)[-1]))
        m = re.search(r"/data/BULLETIN/MDF/mdf_(\d{4})\.csv\.gz$", path)
        if m:
            return httpx.Response(200, content=mdf_csv_gz(int(m.group(1))))
        m = re.search(r"tri_2020_sig_di_(\d\d)\.zip$", path)
        if m:
            return httpx.Response(200, content=tri_zip(self.tmp, m.group(1)))
        if path.endswith(".zip"):
            return httpx.Response(200, content=self.zip)
        if path.endswith("_sites_Metropole.csv"):
            return httpx.Response(200, content=arcep_csv())
        if ".osm.pbf" in path:
            region = "paca" if "provence" in path else "languedoc-roussillon"
            data = self.pbf[region]
            if path.endswith(".md5"):
                md5 = self.md5_override or hashlib.md5(data, usedforsecurity=False).hexdigest()
                return httpx.Response(200, text=f"{md5}  {path.rsplit('/', 1)[-1][:-4]}\n")
            return httpx.Response(200, content=data)
        if "/data-fair/api/v1/datasets/" in path:
            return self._datafair(request, path, q)
        if path.endswith("/gaspar/catnat"):
            wanted = set(q["code_insee"].split(","))
            rows = [r for r in CATNAT_ROWS if r["code_insee"] in wanted]
            return httpx.Response(200, json={"results": len(rows), "page": 1, "total_pages": 1, "data": rows})
        if "/api/2/datasets/sites-indisponibles" in path:
            if path.endswith("/resources/"):
                day = q["q"]
                hits = [{"title": f"{day}.geojson", "url": f"https://static.test/si/{day}.geojson",
                         "extras": {"analysis:checksum": hashlib.sha1(self._day(day), usedforsecurity=False).hexdigest()}}]
                return httpx.Response(200, json={"data": hits if day in OUTAGE_DAYS else [], "total": 1})
            return httpx.Response(200, json={"title": "Sites indisponibles", "license": "fr-lo",
                                             "last_update": "2026-11-28T10:00:00", "resources": {"total": 3}})
        if path.startswith("/si/"):
            return httpx.Response(200, content=self._day(path.rsplit("/", 1)[-1].removesuffix(".geojson")))
        if "/api/explore/v2.1/catalog/datasets/" in path:
            ds = path.split("/datasets/")[1].split("/")[0]
            exports = {"postes-electriques-rte": lambda: RTE_CSV.encode("utf-8"), "trace-du-reseau-grt-250": natran_parquet,
                       "prod-elec-gaz-naturel-fr": plants_csv, "cartographie-du-reseau-grdf-en-service": grdf_parquet}
            if "/exports/" in path:
                return httpx.Response(200, content=exports[ds]())
            return httpx.Response(200, json={"metas": {"default": {"title": ds, "license": "Licence Ouverte v2.0",
                                                                    "records_count": 5}}, "fields": ODS_FIELDS[ds]})
        return self._wfs(q)

    def _datafair(self, request: httpx.Request, path: str, q: dict[str, str]) -> httpx.Response:
        slug = path.split("/datasets/")[1].split("/")[0]
        if slug == TOTALS:
            return self._totals(request, path, q)
        feats = ENEDIS[slug]
        if not path.endswith("/lines"):
            return httpx.Response(200, json={"title": slug, "count": len(feats), "schema": ENEDIS_SCHEMA,
                                             "license": {"title": "Licence Ouverte / Open Licence version 2.0"}})
        size, after = int(q["size"]), int(q.get("after", 0))
        page = feats[after:after + size]
        headers = {}
        if after + size < len(feats):  # Data Fair puts the GeoJSON next link in the Link header
            nxt = request.url.copy_merge_params({"after": str(after + size)})
            headers["Link"] = f'<{nxt}>; rel="next"'
        return httpx.Response(200, headers=headers, json={"type": "FeatureCollection", "total": len(feats),
                                                          "features": page})

    @staticmethod
    def _day(day: str) -> bytes:
        return json.dumps({"type": "FeatureCollection", "features": OUTAGE_DAYS.get(day, [])}).encode()

    def _totals(self, request: httpx.Request, path: str, q: dict[str, str]) -> httpx.Response:
        """A dataset without geometry: CSV only, paged through the Link header; the qs filter is honoured."""
        if not path.endswith("/lines"):
            return httpx.Response(200, json={"title": TOTALS, "count": len(TOTALS_ROWS), "schema": TOTALS_SCHEMA,
                                             "license": {"title": "Licence Ouverte / Open Licence version 2.0"}})
        wanted = set(re.findall(r'code_departement:"(\w+)"', q.get("qs", "")))
        rows = [r for r in TOTALS_ROWS if not wanted or r.split(",")[2].strip('"') in wanted]
        if q["format"] == "json":
            return httpx.Response(200, json={"total": len(rows), "results": []})
        size, after = int(q["size"]), int(q.get("after", 0))
        headers = {}
        if after + size < len(rows):
            headers["Link"] = f'<{request.url.copy_merge_params({"after": str(after + size)})}>; rel=next'
        body = "﻿" + "\n".join([TOTALS_HEADER, *rows[after:after + size]]) + "\n"
        return httpx.Response(200, headers=headers, content=body.encode("utf-8"))

    def _arome(self, request: httpx.Request, path: str) -> httpx.Response:
        """Météo-France's WCS: the key in the apikey header, one coverage per field and run, GeoTIFF subsets."""
        if request.headers.get("apikey") != "test-key":
            return httpx.Response(401, json={"code": 900902, "message": "Missing Credentials"})
        params = request.url.params
        if path.endswith("/DescribeCoverage"):
            cid = params["coverageID"]
            if cid.split("___")[1][:20] not in self.arome_runs:
                return httpx.Response(404, text="<ows:ExceptionReport>NoSuchCoverage</ows:ExceptionReport>")
            return httpx.Response(200, text=arome_description(cid))
        subsets = dict(v[:-1].split("(", 1) for v in params.get_list("subset"))
        cid = params["coverageid"]
        assert params["format"] == "image/tiff" and "apikey" not in params
        return httpx.Response(200, content=arome_grid(cid, subsets, self.arome_units.get(cid.split("___")[0])))

    def _effis(self, q: dict[str, str]) -> httpx.Response:
        """MapServer as EFFIS runs it: GeoJSON named 'geojson', EPSG:4326 only (lat, lon BBOX), no CRS member."""
        if q["REQUEST"] == "DescribeFeatureType":
            return httpx.Response(200, content=EFFIS_XSD.encode())
        feats = effis_features()
        if q.get("RESULTTYPE") == "hits":
            return httpx.Response(200, text=f'<wfs:FeatureCollection numberMatched="{len(feats)}"/>')
        if q["OUTPUTFORMAT"] != "geojson" or q["SRSNAME"] != "EPSG:4326":
            return httpx.Response(502, text="InvalidParameterValue")
        lat0, lon0, lat1, lon1, crs = q["BBOX"].split(",")
        assert crs == "urn:ogc:def:crs:EPSG::4326"
        window = box(float(lon0), float(lat0), float(lon1), float(lat1))
        feats = sorted((f for f in feats if shapely.geometry.shape(f["geometry"]).intersects(window)),
                       key=lambda f: f["properties"][q.get("SORTBY", "id")])
        start, count = int(q["STARTINDEX"]), int(q["COUNT"])
        return httpx.Response(200, json={"type": "FeatureCollection", "features": feats[start:start + count]})

    def _wfs(self, q: dict[str, str]) -> httpx.Response:
        if q["REQUEST"] == "DescribeFeatureType":
            return httpx.Response(200, content=XSD.encode())
        feats = self.deps if q["TYPENAMES"].endswith(":departement") else self.communes
        if q.get("RESULTTYPE") == "hits":
            return httpx.Response(200, text=f'<wfs:FeatureCollection numberMatched="{len(feats)}"/>')
        if "CQL_FILTER" in q:
            wanted = set(re.findall(r"'(\w+)'", q["CQL_FILTER"]))
            feats = [f for f in feats if f["properties"]["code_insee"] in wanted]
        elif "BBOX" in q:
            x0, y0, x1, y1 = (float(v) for v in q["BBOX"].split(",")[:4])
            window = box(x0, y0, x1, y1)
            feats = [f for f in feats if shapely.geometry.shape(f["geometry"]).intersects(window)]
        start, count = int(q["STARTINDEX"]), int(q["COUNT"])
        return httpx.Response(200, json={"type": "FeatureCollection", "crs": CRS_2154,
                                         "features": feats[start:start + count]})


def make_portal(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Portal:
    """Route the connectors' HTTP client to a fresh mock portal (used by the ``portal`` fixture in conftest)."""
    p = Portal(tmp_path)
    monkeypatch.setattr(conn_mod, "_client", lambda *a: httpx.Client(transport=httpx.MockTransport(p.handler)))
    monkeypatch.setattr(conn_mod.WfsConnector, "PAGE", 2)  # exercise paging
    monkeypatch.setattr(conn_mod.DataFairConnector, "PAGE", 1)
    monkeypatch.setattr(conn_mod.MeteoFranceWcsConnector, "MIN_INTERVAL_S", 0.0)  # no pacing against the mock
    monkeypatch.setattr(conn_mod, "_utcnow", lambda: pd.Timestamp(AROME_NOW).to_pydatetime())
    monkeypatch.setenv("METEOFRANCE_API_KEY", "test-key")
    return p


def fetch_all(root: Path, source_ids: tuple[str, ...]) -> None:
    specs = load_sources()
    for sid in source_ids:
        fetch_snapshot(specs[sid], TERR, root=root)


TERRITORY_SOURCES = ("ign.admin_express.departement", "ign.admin_express.commune", "insee.filosofi2021_200m")
ELECTRICITY_SOURCES = ("rte.postes", "enedis.poste_electrique", "enedis.reseau_hta", "enedis.reseau_souterrain_hta",
                       "enedis.network_totals",
                       "osm.geofabrik.paca", "osm.geofabrik.languedoc_roussillon")
TELECOM_SOURCES = ("arcep.sites", "osm.geofabrik.paca", "osm.geofabrik.languedoc_roussillon")
GAS_SOURCES = ("natran.trace250", "grdf.network", "odre.gas_power_plants", "osm.geofabrik.paca",
               "osm.geofabrik.languedoc_roussillon")
OBSERVATION_SOURCES = ("georisques.catnat", "arcep.outages_2026_10")
FLOOD_SOURCES = tuple(f"georisques.tri2020_{d}" for d in ("13", "30", "34", "83", "84"))
WILDFIRE_SOURCES = ("effis.burnt_areas", "bdiff.incendies_13", "ddtm13.alea_subi")
FORECAST_SOURCES = ("meteofrance.arome_fire",)
FIRE_WEATHER_SOURCES = ("meteofrance.hourly_13_2010_2019", "meteofrance.hourly_13_2020_2024", "meteofrance.hourly_13_latest",
                        "meteofrance.mdf_2024", "meteofrance.mdf_2025", "meteofrance.mdf_2026")
