"""Acceptance criteria of ADR-0011 (the workspace and its local web API), as executable tests.

AC2 and AC3 run apps/web/e2e in a real browser. They need the pages' packages (`npm ci` in apps/web); without them
they are skipped, and CI's `workspace` job runs the same browser tests.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from resilink.domain.vocab import Tier
from resilink.ops import REGISTRY, SideEffect, call
from resilink.ops.recording import make_context
from resilink_web.server import create_app, exposed_ops

SYN = "synthetic-2026.11.0"
BASE = "http://127.0.0.1:8600"
WEB = Path(__file__).resolve().parents[2] / "apps" / "web"


@pytest.fixture(scope="module")
def client(release):
    with TestClient(create_app(), base_url=BASE) as c:
        yield c


def post(client, op, payload, **headers):
    return client.post(f"/api/v1/ops/{op}", json=payload, headers=headers)


@pytest.fixture(scope="module")
def browser(tmp_path_factory) -> dict[str, str]:
    """The outcome of every browser test, by title."""
    nodejs = Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "nodejs"
    path = os.environ["PATH"] + os.pathsep + str(nodejs)
    npx = shutil.which("npx", path=path)
    if npx is None or not (WEB / "node_modules" / "@playwright").is_dir():
        pytest.skip("the workspace's packages are not installed (npm ci in apps/web)")
    tmp = tmp_path_factory.mktemp("workspace")
    env = os.environ | {"PATH": path, "RESILINK_E2E_DATA": str(tmp / "data"), "PLAYWRIGHT_JSON_OUTPUT_NAME": str(tmp / "e2e.json")}
    done = subprocess.run([npx, "playwright", "test", "--reporter=json"], cwd=WEB, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=180)
    out = tmp / "e2e.json"
    assert out.exists(), f"the browser tests did not run: {done.stdout[-800:]}{done.stderr[-800:]}"
    report = json.loads(out.read_text(encoding="utf-8"))
    assert not report["errors"], report["errors"]
    return {spec["title"]: spec["tests"][0]["status"] for suite in report["suites"] for spec in suite["specs"]}


@pytest.mark.acceptance("ADR-0011/AC1")
def test_ac1_the_web_api_gives_the_read_operations_and_only_them(client):
    names = {s.name for s in exposed_ops()}
    assert names == {s.name for s in REGISTRY.all() if s.side_effect == SideEffect.READ and s.min_tier <= Tier.INTERNAL}
    for op in ("proposals.decide", "findings.propose", "experiments.submit"):
        assert post(client, op, {}).status_code in (404, 405)
    paths = client.get("/api/openapi.json").json()["paths"]
    assert {p.removeprefix("/api/v1/ops/") for p in paths if p.startswith("/api/v1/ops/")} == names

    payload = {"type": "asset", "release": SYN, "query": "mobile", "limit": 5, "with_geometry": True}
    here = post(client, "objects.search", payload)
    there = call("objects.search", payload, make_context("human:test", record=False)).output
    assert here.status_code == 200 and here.json()["output"] == there.model_dump(mode="json")
    assert here.json()["call_id"].startswith("call-"), "every call is recorded (I6)"


@pytest.mark.acceptance("ADR-0011/AC2")
def test_ac2_one_selection_shows_in_every_panel(browser):
    assert {t: s for t, s in browser.items() if not t.startswith("AC3")} \
        == {t: "expected" for t in browser if not t.startswith("AC3")}
    assert any(t.startswith("AC2") for t in browser)


@pytest.mark.acceptance("ADR-0011/AC3")
def test_ac3_the_map_shows_details_under_the_pointer_and_opens_on_click(browser):
    assert [s for t, s in browser.items() if t.startswith("AC3")] == ["expected"]


@pytest.mark.acceptance("ADR-0011/AC4")
def test_ac4_clearance_is_never_raised_and_other_sites_are_refused(client):
    search = {"type": "benchmark_score"}  # an internal type on every territory
    assert post(client, "objects.search", search).status_code == 200
    assert post(client, "objects.search", search, **{"X-Resilink-Clearance": "public"}).status_code == 403
    assert post(client, "objects.search", search, **{"X-Resilink-Clearance": "restricted"}).status_code == 403
    assert post(client, "objects.search", search, **{"X-Resilink-Clearance": "nonsense"}).status_code == 422
    assert client.get("/api/v1/session").json()["clearances"] == ["public", "internal"]
    assert post(client, "objects.types", {}, Origin=BASE).status_code == 200
    assert post(client, "objects.types", {}, Origin="https://example.org").status_code == 403
    assert post(client, "objects.types", {}, Host="evil.example").status_code == 400  # DNS rebinding
