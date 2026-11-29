"""Vector tiles (P1c): tilesets exported to FlatGeobuf in WGS84 and handed to tippecanoe; a manifest records them."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import geopandas as gpd
import pytest

from resilink.etl.tiles import build_tiles, load_manifest
from resilink.synthetic import SYNTHETIC_RELEASE_ID, ensure_synthetic_release


def test_tilesets_are_exported_split_and_recorded(tmp_path: Path):
    ensure_synthetic_release(tmp_path)
    calls: list[list[str]] = []

    def fake_tippecanoe(args: list[str], root: Path) -> None:
        src = root / args[-1].removeprefix("/data/")
        frame = gpd.read_file(src)
        assert frame.crs.to_epsg() == 4326 and len(frame) > 0
        if "-l" in args and args[args.index("-l") + 1] == "elec_mv":
            assert set(frame.columns) == {"rid", "k", "layer", "class", "geometry"}
            assert set(frame["class"]) <= {"line_mv_aerial", "cable_mv"}
        calls.append(args)
        (root / args[args.index("-o") + 1].removeprefix("/data/")).write_bytes(b"pmtiles")

    built = {t.name: t for t in build_tiles(SYNTHETIC_RELEASE_ID, root=tmp_path, runner=fake_tippecanoe)}
    assert {"admin", "elec_hv", "elec_mv", "elec_mvlv", "gas_tx", "telecom"} <= set(built)
    assert {f"hazard_flood_flood_rp{rp}" for rp in (10, 100, 1000)} <= set(built)  # one tileset per scenario
    assert not {"hazard_wildfire", "wildfire_zones"} & set(built)  # no wildfire events nor hazard map: skipped
    assert built["elec_mv"].tier == "internal" and built["admin"].tier == "public"
    assert all("backhaul" not in a for args in calls for a in args)  # logical links are never tiled
    assert (tmp_path / "tiles" / f"{SYNTHETIC_RELEASE_ID}__elec_mv.pmtiles").exists()
    assert not list((tmp_path / "tiles" / ".src").glob("*.fgb"))  # sources removed once tiled
    m = load_manifest(SYNTHETIC_RELEASE_ID, tmp_path)
    assert m["tilesets"]["elec_mv"]["zooms"] == [10, 15] and m["release_content_hash"]
    mv = next(a for a in calls if a[a.index("-l") + 1] == "elec_mv")
    assert mv[mv.index("-Z") + 1] == "10" and mv[mv.index("-z") + 1] == "15" and "--drop-densest-as-needed" in mv

    build_tiles(SYNTHETIC_RELEASE_ID, root=tmp_path, only=["admin"], runner=fake_tippecanoe)
    assert set(load_manifest(SYNTHETIC_RELEASE_ID, tmp_path)["tilesets"]) == set(built)  # partial rebuild keeps the rest
    with pytest.raises(ValueError, match="unknown tilesets"):
        build_tiles(SYNTHETIC_RELEASE_ID, root=tmp_path, only=["nope"], runner=fake_tippecanoe)


def test_footprint_tilesets_keep_to_their_hazard():
    """A release holds several hazards: flood tilesets take flood footprints only, the wildfire catalogue is one
    tileset, and a tileset whose table the release lacks is skipped."""
    from typing import ClassVar

    import pandas as pd
    from shapely.geometry import box

    from resilink.etl.tiles import _frames
    from resilink.io.paths import load_yaml

    class Rel:  # a stub of the release reader
        tables: ClassVar[dict] = {"hazard_scenarios": pd.DataFrame({"scenario_id": ["f1", "w1", "w2"],
                                                    "hazard": ["flood", "wildfire", "wildfire"]}),
                  "hazard_footprints": gpd.GeoDataFrame({
                      "scenario_id": ["f1", "w1", "w2"], "band": ["1-2", "burnt", "burnt"], "im_max": [2.0, 1.0, 1.0],
                      "season": [None, 2020, 2021],
                      "geometry": [box(900_000 + i * 1000, 6_250_000, 900_500 + i * 1000, 6_250_500) for i in range(3)]},
                      crs="EPSG:2154")}

        def has(self, table: str) -> bool:
            return table in self.tables

        def read(self, table: str):
            return self.tables[table]

    specs = load_yaml("configs/layers.yaml")["tilesets"]
    assert [suffix for suffix, _ in _frames(Rel(), specs["hazard_flood"])] == ["_f1"]
    (suffix, fires), = _frames(Rel(), specs["hazard_wildfire"])
    assert suffix == "" and list(fires["scenario_id"]) == ["w1", "w2"] and fires.crs.to_epsg() == 4326
    assert _frames(Rel(), specs["wildfire_zones"]) == []


def _tippecanoe_image_present() -> bool:
    """Only where the image was built (`docker compose -f docker/compose.yaml --profile tools build`): CI runners
    have Docker but must not build images inside the test suite."""
    docker = shutil.which("docker")
    if docker is None:
        return False
    done = subprocess.run([docker, "image", "inspect", "resilink/tippecanoe:2.79.0"], capture_output=True, check=False)
    return done.returncode == 0


@pytest.mark.skipif(not _tippecanoe_image_present(), reason="needs Docker and the tippecanoe image (D-DOCKER)")
def test_tippecanoe_container_builds_a_real_pmtiles(tmp_path: Path):
    ensure_synthetic_release(tmp_path)
    build_tiles(SYNTHETIC_RELEASE_ID, root=tmp_path, only=["admin"])
    assert (tmp_path / "tiles" / f"{SYNTHETIC_RELEASE_ID}__admin.pmtiles").read_bytes()[:7] == b"PMTiles"
