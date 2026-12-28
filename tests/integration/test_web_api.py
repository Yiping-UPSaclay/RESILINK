"""The local web API (ADR-0011): the lab's read operations over HTTP, errors, tiles and search. The rest is in
tests/acceptance/test_adr0011.py."""

from __future__ import annotations

import json

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from resilink.domain.vocab import Tier
from resilink.objects.data import _newest_first
from resilink.ops import call
from resilink.ops.recording import make_context
from resilink_web.server import create_app

SYN = "synthetic-2026.11.0"
BASE = "http://127.0.0.1:8600"


@pytest.fixture(scope="module")
def client(release):
    with TestClient(create_app(), base_url=BASE) as c:
        yield c


def post(client, op, payload, **headers):
    return client.post(f"/api/v1/ops/{op}", json=payload, headers=headers)


def test_errors_say_what_is_wrong(client):
    missing = post(client, "objects.get", {"type": "asset", "id": "nope", "release": SYN})
    assert missing.status_code == 404 and "nope" in missing.json()["detail"]
    assert post(client, "objects.get", {"type": "asset"}).status_code == 422
    assert post(client, "objects.positions", {"type": "rule"}).status_code == 422


def test_tiles_come_in_ranges_within_the_clearance(tmp_path):
    (tmp_path / "tiles").mkdir()
    spec = {"zooms": [4, 12], "features": 1, "attribution": "x"}
    sets = {"admin": {**spec, "name": "admin", "tier": "public", "file": "r-1__admin.pmtiles"},
            "elec": {**spec, "name": "elec", "tier": "internal", "file": "r-1__elec.pmtiles"}}
    (tmp_path / "tiles" / "r-1__tiles.json").write_text(json.dumps({"tilesets": sets}), encoding="utf-8")
    for s in sets.values():
        (tmp_path / "tiles" / s["file"]).write_bytes(bytes(range(100)))
    (tmp_path / "tiles" / "secret.pmtiles").write_bytes(b"not in the manifest")
    with TestClient(create_app(tmp_path), base_url=BASE) as c:
        part = c.get("/tiles/r-1/admin.pmtiles", headers={"Range": "bytes=10-19"})
        assert part.status_code == 206 and part.content == bytes(range(10, 20))
        assert c.get("/tiles/r-1/elec.pmtiles").status_code == 200
        assert c.get("/tiles/r-1/elec.pmtiles?clearance=public").status_code == 403
        assert [t["name"] for t in c.get("/api/v1/tiles/r-1?clearance=public").json()["tilesets"]] == ["admin"]
        assert c.get("/tiles/r-1/secret.pmtiles").status_code == 404
        assert c.get("/tiles/..%5Cr-1/admin.pmtiles").status_code == 404
        assert c.get("/api/v1/tiles/unknown").json()["tilesets"] == []


def test_words_in_any_order_and_without_accents_find_an_object(release):
    ctx = make_context("human:test", tier=Tier.INTERNAL, record=False)
    names = call("objects.search", {"type": "asset", "release": SYN, "query": "s00 MOBILE"}, ctx).output
    assert names.total >= 1 and "S00" in names.objects[0]["title"]
    found = call("objects.find", {"query": "mobile s00", "release": SYN}, ctx).output.groups
    assert found[0]["type"] == "asset" and "S00" in found[0]["objects"][0]["title"]
    pos = call("objects.positions", {"type": "asset", "release": SYN, "limit": 3}, ctx).output
    everything = call("objects.positions", {"type": "asset", "release": SYN, "limit": 5000}, ctx).output
    assert pos.bounds == everything.bounds == [min(everything.lon), min(everything.lat), max(everything.lon), max(everything.lat)]
    assert pos.ids[0] == everything.ids[0] and pos.ids[-1] == everything.ids[-1], "an even sample, not the first ones"
    assert pos.shown == 3 < pos.total and len(pos.ids) == len(pos.lon) == len(pos.lat) == len(pos.groups) == 3


def test_runs_scores_and_proposals_come_newest_first():
    df = pd.DataFrame({"id": list("abc"), "finished_at": ["2026-12-01T10:00:00", None, "2026-12-03T10:00:00"]})
    assert _newest_first(df, "finished_at")["id"].tolist() == ["c", "a", "b"]
