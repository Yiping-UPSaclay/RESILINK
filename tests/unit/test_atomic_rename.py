"""Releases and run results are renamed into place; a transient Windows sharing violation is retried, not fatal."""

from __future__ import annotations

from pathlib import Path

import pytest

from resilink.io import atomic


def test_rename_retries_a_transient_permission_error(tmp_path, monkeypatch):
    src, dst = tmp_path / ".tmp", tmp_path / "final"
    src.mkdir()
    (src / "a.txt").write_text("x", encoding="utf-8")
    real, calls = Path.rename, []

    def flaky(self, target):
        calls.append(target)
        if len(calls) < 3:
            raise PermissionError(5, "Access is denied")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", flaky)
    atomic.rename_dir(src, dst, first_wait_s=0.001)
    assert len(calls) == 3 and (dst / "a.txt").read_text(encoding="utf-8") == "x" and not src.exists()


def test_a_lasting_permission_error_is_raised(tmp_path, monkeypatch):
    def denied(self, target):
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(Path, "rename", denied)
    with pytest.raises(PermissionError):
        atomic.rename_dir(tmp_path / "a", tmp_path / "b", attempts=3, first_wait_s=0.001)
