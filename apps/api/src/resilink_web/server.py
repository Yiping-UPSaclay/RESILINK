"""The lab's local web server (ADR-0011): the workspace, and the operations it calls.

One route per READ operation, generated from the Operation Registry like the MCP tools and the CLI, so the workspace
has no data access of its own (invariant I7). The server is for the person at this computer:

* it listens on 127.0.0.1 only and answers only requests addressed to it by that name, from its own pages;
* besides reading, it takes the few actions named in ``ACTIONS`` and ``LONG`` (ADR-0015): add a study, a method or an answer
  on this computer, and compute a study. They must come from the lab's own page, and are recorded as this person's. Nothing
  here proposes or decides: that stays in the CLI, the Streamlit lab and its Review queue (invariant I2);
* it serves at most ``internal`` data. A request may ask for a lower clearance, never a higher one; restricted results
  (asset-level vulnerability, operator data) are refused.

Map tiles (PMTiles) are served from ``data/tiles`` with HTTP ranges, so the maps need no Docker.
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import shutil
import subprocess
import threading
import webbrowser
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

import uvicorn
from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError, create_model
from starlette.middleware.trustedhost import TrustedHostMiddleware

from resilink.domain.vocab import Tier
from resilink.etl.tiles import load_manifest, tiles_dir
from resilink.io.paths import repo_root
from resilink.io.release import list_releases
from resilink.ops import REGISTRY, OpContext, OpDenied, OpSpec, SideEffect, call, load_builtin_ops
from resilink.ops.recording import make_context
from resilink.ops.registry import authorize
from resilink.synthetic import ensure_synthetic_release
from resilink_web.jobs import Busy, Jobs

HOST = "127.0.0.1"
PORT = 8600
MAX_TIER = Tier.INTERNAL
WEB = Path("apps") / "web"
ACTIONS = ("studies.create", "methods.create")  # what a person may add from the pages (ADR-0015), at once
LONG = ("studies.compute", "studies.add_answer")  # and what takes minutes: followed at /api/v1/jobs
BASEMAP = "https://data.geopf.fr"  # IGN's open map service, the only other server the page may talk to
CSP = "; ".join(["default-src 'self'", f"connect-src 'self' {BASEMAP}", f"img-src 'self' data: blob: {BASEMAP}",
                 "worker-src 'self' blob:", "style-src 'self' 'unsafe-inline'", "font-src 'self' data:",
                 "object-src 'none'", "base-uri 'none'", "frame-ancestors 'none'"])
_NAME = re.compile(r"[\w.-]+")


def exposed_ops() -> list[OpSpec]:
    """The operations of the web API that only read, up to the server's clearance."""
    load_builtin_ops()
    return REGISTRY.allowed(max_side_effect=SideEffect.READ, tier=MAX_TIER)


def from_the_page(request: Request) -> None:
    """An action comes from the lab's own page: a browser always says so, and another site cannot claim it. (Requests of
    other sites are refused before; this also refuses those that do not say where they come from.)"""
    if not request.headers.get("origin"):
        raise HTTPException(403, "actions are taken from the workspace's own pages; in a terminal, use `resilink studies`")


def _clearance(asked: str | None) -> Tier:
    if not asked:
        return MAX_TIER
    try:
        tier = Tier.parse(asked)
    except KeyError:
        raise HTTPException(422, f"unknown clearance {asked!r}") from None
    if tier > MAX_TIER:
        raise HTTPException(403, f"this server gives at most '{MAX_TIER.label}' data")
    return tier


class _Contexts:
    """One recorded context per clearance: every call is logged as this computer's user (invariant I6)."""

    def __init__(self, data: Path | None) -> None:
        self.data, self._lock, self._known = data, threading.Lock(), dict[tuple[Tier, SideEffect], OpContext]()

    def __call__(self, tier: Tier, autonomy: SideEffect = SideEffect.READ) -> OpContext:
        with self._lock:
            if (tier, autonomy) not in self._known:
                self._known[tier, autonomy] = make_context(f"human:{getpass.getuser()}", tier=tier, autonomy=autonomy,
                                                           data=self.data)
            return self._known[tier, autonomy]


def _add_op(app: FastAPI, spec: OpSpec, contexts: _Contexts) -> None:
    reply = create_model(f"{spec.output_model.__name__}Reply", call_id=(str, ...), op=(str, ...),
                         output=(spec.output_model, ...))

    def handler(payload: Any, clearance: str | None = None) -> Response:
        try:
            result = call(spec.name, payload, contexts(_clearance(clearance), spec.side_effect))
        except OpDenied as exc:
            raise HTTPException(403, str(exc)) from exc
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(404 if str(exc).startswith("no ") else 422, str(exc)) from exc
        return Response(result.to_json(), media_type="application/json")

    handler.__annotations__ = {"payload": Annotated[spec.input_model, Body()],  # type: ignore[valid-type]
                               "clearance": Annotated[str | None, Header(alias="X-Resilink-Clearance")],
                               "return": Response}
    app.post(f"/api/v1/ops/{spec.name}", operation_id=spec.tool_name, summary=spec.name, description=spec.summary,
             response_model=None, responses={200: {"model": reply}}, tags=[spec.name.split(".")[0]],
             dependencies=[] if spec.side_effect == SideEffect.READ else [Depends(from_the_page)])(handler)


def default_release(root: Path | None) -> str | None:
    """The release to open first: the newest of a real territory, else the synthetic one."""
    ids = [m.release_id for m in list_releases(root)]
    real = [i for i in ids if not i.startswith("synthetic")]
    return (real or ids or [None])[-1]


_FIRST_RELEASE = threading.Lock()


def opening_release(root: Path | None) -> str:
    """The release the workspace opens. A lab without any gets the synthetic one, so there is something to see."""
    with _FIRST_RELEASE:
        return default_release(root) or ensure_synthetic_release(root).release_id


def _add_jobs(app: FastAPI, jobs: Jobs, contexts: _Contexts) -> None:
    """The operations that take minutes: started, followed and stopped."""

    @app.get("/api/v1/jobs", tags=["jobs"])
    def followed() -> dict[str, Any]:
        """What is being computed, and what was: its step, how long it has taken, its answer or its problem."""
        return {"jobs": jobs.list()}

    @app.post("/api/v1/jobs/{op}", tags=["jobs"], status_code=202, dependencies=[Depends(from_the_page)])
    def start(op: str, payload: Annotated[dict[str, Any], Body()],
              clearance: Annotated[str | None, Header(alias="X-Resilink-Clearance")] = None) -> dict[str, Any]:
        """Start one of the long operations. One runs at a time."""
        if op not in LONG:
            raise HTTPException(404, "no such computation")
        spec, tier = REGISTRY.get(op), _clearance(clearance)
        asked = spec.input_model.model_validate(payload).model_dump(mode="json")
        try:
            authorize(spec, contexts(tier, spec.side_effect))
            return jobs.start(op, asked, tier.label)
        except OpDenied as exc:
            raise HTTPException(403, str(exc)) from exc
        except Busy as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/v1/jobs/{job_id}/stop", tags=["jobs"], dependencies=[Depends(from_the_page)])
    def stop(job_id: str) -> dict[str, Any]:
        """Stop a computation. What it had finished is kept."""
        try:
            return jobs.stop(job_id)
        except KeyError:
            raise HTTPException(404, "no such computation") from None


def create_app(data: Path | None = None, web: Path | None = None) -> FastAPI:
    contexts, jobs = _Contexts(data), Jobs(data)

    @asynccontextmanager
    async def while_open(_: FastAPI) -> AsyncIterator[None]:
        yield
        jobs.close()

    app = FastAPI(title="RESILINK lab", version="0.1.0", docs_url="/api/docs", openapi_url="/api/openapi.json",
                  redoc_url=None, lifespan=while_open,
                  description="The lab's operations for the person at this computer: reading, and adding studies and methods.")

    @app.middleware("http")
    async def own_pages_only(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
            return JSONResponse({"detail": "requests come from the workspace's own pages only"}, status_code=403)
        response = await call_next(request)
        if not request.url.path.startswith("/api/docs"):
            response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[HOST, "localhost"])

    @app.exception_handler(ValidationError)
    async def invalid(_: Request, exc: ValidationError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=422)

    for spec in [*exposed_ops(), *map(REGISTRY.get, ACTIONS)]:
        _add_op(app, spec, contexts)
    _add_jobs(app, jobs, contexts)

    @app.get("/api/v1/session", tags=["workspace"])
    def session() -> dict[str, Any]:
        """What the workspace opens with."""
        return {"clearances": [t.label for t in Tier if t <= MAX_TIER], "clearance": MAX_TIER.label,
                "release": opening_release(data), "basemap": BASEMAP}

    @app.get("/api/v1/tiles/{release}", tags=["workspace"])
    def tilesets(release: str, clearance: str | None = None) -> dict[str, Any]:
        """The map layers of a release that the clearance may see (none when its tiles are not built)."""
        tier = _clearance(clearance)
        sets = (load_manifest(release, data) or {}).get("tilesets", {}) if _NAME.fullmatch(release) else {}
        return {"release": release, "tilesets": [
            {k: v[k] for k in ("name", "tier", "zooms", "features", "attribution")}
            for v in sets.values() if Tier.parse(v["tier"]) <= tier]}

    @app.get("/tiles/{release}/{name}.pmtiles", tags=["workspace"])
    def tiles(release: str, name: str, clearance: str | None = None) -> FileResponse:
        """One tileset. Only files named in the release's manifest are served, within the clearance."""
        sets = (load_manifest(release, data) or {}).get("tilesets", {}) if _NAME.fullmatch(release) else {}
        spec = sets.get(name)
        if spec is None:
            raise HTTPException(404, "no such tileset")
        if Tier.parse(spec["tier"]) > _clearance(clearance):
            raise HTTPException(403, f"tileset {name} needs '{spec['tier']}' clearance")
        path = tiles_dir(data) / spec["file"]
        if not path.is_file():
            raise HTTPException(404, "tileset not built")
        return FileResponse(path, media_type="application/octet-stream", headers={"Cache-Control": "private, no-cache"})

    if web is not None and (web / "index.html").is_file():
        app.mount("/", StaticFiles(directory=web, html=True), name="workspace")
    return app


def _warm_up(data: Path | None) -> None:
    """Load the first release in the background: its assets and inferred dependencies take a few seconds once."""
    from resilink.objects import ObjectService
    from resilink.objects.data import dependency_frame

    release = opening_release(data)
    ObjectService(data, MAX_TIER.label).find("warm up", release)
    dependency_frame(release, str(data) if data else "")


def _npm() -> str | None:
    found = shutil.which("npm")
    usual = Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "nodejs" / "npm.cmd"
    return found or (str(usual) if usual.is_file() else None)


def build_workspace(root: Path, force: bool = False) -> Path:
    """The built pages (``apps/web/dist``), built first when missing or older than their sources."""
    web, dist = root / WEB, root / WEB / "dist"
    sources = [p for p in (web / "src").rglob("*") if p.is_file()] + [web / "package-lock.json", web / "index.html"]
    built = (dist / "index.html").stat().st_mtime if (dist / "index.html").is_file() else 0.0
    if not force and built >= max(p.stat().st_mtime for p in sources if p.exists()):
        return dist
    npm = _npm()
    if npm is None:
        raise SystemExit("The workspace pages are not built and Node.js was not found. Install Node.js LTS "
                         "(https://nodejs.org), then run resilink-web again.")
    env = {**os.environ, "PATH": str(Path(npm).parent) + os.pathsep + os.environ.get("PATH", "")}
    if not (web / "node_modules").is_dir():
        print("Installing the workspace's packages (first time only)...", flush=True)
        subprocess.run([npm, "ci", "--no-fund", "--no-audit"], cwd=web, env=env, check=True)
    print("Building the workspace...", flush=True)
    subprocess.run([npm, "run", "build"], cwd=web, env=env, check=True)
    return dist


def main() -> None:
    parser = argparse.ArgumentParser(prog="resilink-web", description="Open the RESILINK workspace in the browser.")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    parser.add_argument("--rebuild", action="store_true", help="build the pages again")
    args = parser.parse_args()
    dist = build_workspace(repo_root(), args.rebuild)
    threading.Thread(target=_warm_up, args=(None,), daemon=True).start()
    url = f"http://{HOST}:{args.port}"
    print(f"RESILINK workspace: {url}  (Ctrl+C to stop)", flush=True)
    if not args.no_browser:
        threading.Timer(1.5, webbrowser.open, [url]).start()
    uvicorn.run(create_app(web=dist), host=HOST, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
