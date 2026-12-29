"""Long operations asked from the workspace: one at a time, each in a process of its own that can be followed and stopped.

A simulation takes minutes and every processor. In a process of its own it never blocks the pages, closing the browser
does not stop it, and stopping it stops its workers too. What a stopped computation had finished is kept and reused.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

KEPT = 20  # finished ones a page can still ask about


class Busy(RuntimeError):
    """Another computation is running."""


@dataclass
class Job:
    op: str
    study_id: str
    job_id: str = field(default_factory=lambda: "job-" + uuid.uuid4().hex[:12])
    state: Literal["running", "done", "failed", "stopped"] = "running"
    step: str = "Starting"
    problem: str = ""
    output: dict[str, Any] | None = None
    started_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    began: float = field(default_factory=time.monotonic)
    ended: float | None = None
    process: subprocess.Popen[str] | None = None

    def public(self) -> dict[str, Any]:
        seconds = (self.ended or time.monotonic()) - self.began
        return {**{k: getattr(self, k) for k in ("job_id", "op", "study_id", "state", "step", "problem", "output", "started_at")},
                "elapsed_s": round(seconds, 1)}


def _stop_all_of(process: subprocess.Popen[str]) -> None:
    """The process and every process it started."""
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, check=False)
    else:
        os.killpg(process.pid, signal.SIGKILL)
    process.wait(timeout=30)


class Jobs:
    def __init__(self, data: Path | None) -> None:
        self.data, self._lock, self._jobs = data, threading.Lock(), dict[str, Job]()

    def list(self) -> list[dict[str, Any]]:
        """The running one first, then the latest."""
        with self._lock:
            found = sorted(self._jobs.values(), key=lambda j: (j.state != "running", -j.began))
        return [j.public() for j in found]

    def start(self, op: str, payload: dict[str, Any], tier: str) -> dict[str, Any]:
        with self._lock:
            if any(j.state == "running" for j in self._jobs.values()):
                raise Busy("The lab is already computing. Wait until it has finished, or stop it.")
            job = Job(op=op, study_id=str(payload.get("study_id", "")))
            own_group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
            job.process = subprocess.Popen(  # type: ignore[call-overload]
                [sys.executable, "-X", "utf8", "-m", "resilink_web.job"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                text=True, encoding="utf-8", **own_group)
            self._jobs[job.job_id] = job
            for old in sorted(self._jobs.values(), key=lambda j: j.began)[:-KEPT]:
                del self._jobs[old.job_id]
        threading.Thread(target=self._follow, args=(job, json.dumps(
            {"op": op, "payload": payload, "tier": tier, "data": str(self.data) if self.data else None})), daemon=True).start()
        return job.public()

    def _follow(self, job: Job, asked: str) -> None:
        process = job.process
        assert process is not None and process.stdin is not None and process.stdout is not None
        try:
            process.stdin.write(asked + "\n")
            process.stdin.close()
        except OSError:
            pass  # it ended before reading: told below
        for line in process.stdout:
            said = json.loads(line)
            job.step, job.problem = said.get("step", job.step), said.get("problem", job.problem)
            job.output = said.get("output", job.output)
        process.wait()
        with self._lock:
            job.ended = time.monotonic()
            if job.state == "running":
                job.state = "done" if job.output is not None else "failed"
                if job.state == "failed" and not job.problem:
                    job.problem = "The computation ended before its answer. The terminal of the lab's server says more."

    def stop(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(job_id)
            if job.state == "running":
                job.state = "stopped"
        if job.process is not None:
            _stop_all_of(job.process)
        return job.public()

    def close(self) -> None:
        """The server ends: so does what it computes."""
        for job in list(self._jobs.values()):
            if job.state == "running":
                self.stop(job.job_id)
