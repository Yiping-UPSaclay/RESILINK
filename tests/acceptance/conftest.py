"""Acceptance-criterion bookkeeping for progress tracking (docs/roadmap.yaml, tools/progress.py).

Each acceptance test carries ``@pytest.mark.acceptance("<criterion id>")``. Criteria that are not built yet are
marked ``xfail(strict=True)``: they report "not met" today, and the suite fails as soon as one starts passing,
which is the signal to remove its ``xfail`` and count it as met. When ``RESILINK_PROGRESS_OUT`` is set, the
outcome of every criterion is written there as JSON.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "apps" / "web"
_OUTCOMES: dict[str, dict[str, str]] = {}


def _status(rep: pytest.TestReport) -> str:
    if hasattr(rep, "wasxfail"):
        return "not_met"
    if rep.skipped:
        return "not_run"
    if rep.passed:
        return "met"
    if "XPASS(strict)" in str(rep.longrepr):
        return "met_remove_xfail"
    return "failing"


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    outcome = yield
    rep = outcome.get_result()
    marker = item.get_closest_marker("acceptance")
    if marker is None or rep.when not in ("setup", "call"):
        return
    if rep.when == "setup" and rep.passed:
        return
    for criterion in marker.args:
        _OUTCOMES[criterion] = {"status": _status(rep), "test": item.nodeid}


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    out = os.environ.get("RESILINK_PROGRESS_OUT")
    if out and _OUTCOMES:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(_OUTCOMES, indent=2, sort_keys=True), encoding="utf-8")


def _specs(suite: dict) -> list[dict]:
    """The tests of a Playwright suite, those in its groups (``test.describe``) included."""
    return [*suite.get("specs", []), *(spec for group in suite.get("suites", []) for spec in _specs(group))]


@pytest.fixture(scope="session")
def browser(tmp_path_factory) -> dict[str, str]:
    """The outcome of every browser test of the workspace, by title (run once for all the criteria that need it)."""
    nodejs = Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "nodejs"
    path = os.environ["PATH"] + os.pathsep + str(nodejs)
    npx = shutil.which("npx", path=path)
    if npx is None or not (WEB / "node_modules" / "@playwright").is_dir():
        pytest.skip("the workspace's packages are not installed (npm ci in apps/web)")
    tmp = tmp_path_factory.mktemp("workspace")
    env = os.environ | {"PATH": path, "RESILINK_E2E_DATA": str(tmp / "data"), "PLAYWRIGHT_JSON_OUTPUT_NAME": str(tmp / "e2e.json")}
    done = subprocess.run([npx, "playwright", "test", "--reporter=json"], cwd=WEB, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=300)
    out = tmp / "e2e.json"
    assert out.exists(), f"the browser tests did not run: {done.stdout[-800:]}{done.stderr[-800:]}"
    report = json.loads(out.read_text(encoding="utf-8"))
    assert not report["errors"], report["errors"]
    specs = [spec for suite in report["suites"] for spec in _specs(suite)]
    for spec in specs:  # shown by pytest beside the criterion that fails
        for error in (e for r in spec["tests"][0]["results"] for e in r.get("errors", [])):
            print(f"{spec['title']}: {error.get('message', '')[:1500]}")
    return {spec["title"]: spec["tests"][0]["status"] for spec in specs}
