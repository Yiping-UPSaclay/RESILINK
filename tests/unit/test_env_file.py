"""Keys in .env reach the environment through the entry points; the environment wins, and tests never read .env."""

from __future__ import annotations

import os
from pathlib import Path

from resilink.io.paths import load_env_file


def test_env_file_fills_only_what_the_environment_lacks(tmp_path: Path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("﻿# comment\nRESILINK_T_A=from-file\nRESILINK_T_B=from-file\nRESILINK_T_EMPTY=\n"
                   "export RESILINK_T_Q=\"quoted value\"\nnot a line\n", encoding="utf-8")
    monkeypatch.setenv("RESILINK_DOTENV", "on")
    monkeypatch.setenv("RESILINK_T_B", "from-shell")
    for name in ("RESILINK_T_A", "RESILINK_T_EMPTY", "RESILINK_T_Q"):
        monkeypatch.delenv(name, raising=False)
    assert load_env_file(env) == ["RESILINK_T_A", "RESILINK_T_Q"]  # names only, never values
    assert os.environ["RESILINK_T_A"] == "from-file" and os.environ["RESILINK_T_B"] == "from-shell"
    assert os.environ["RESILINK_T_Q"] == "quoted value" and "RESILINK_T_EMPTY" not in os.environ
    for name in ("RESILINK_T_A", "RESILINK_T_Q"):
        monkeypatch.delenv(name)


def test_the_test_suite_never_reads_env_file(tmp_path: Path, monkeypatch):
    (tmp_path / ".env").write_text("RESILINK_T_C=x\n", encoding="utf-8")
    monkeypatch.delenv("RESILINK_T_C", raising=False)
    assert os.environ["RESILINK_DOTENV"] == "off"  # set by conftest
    assert load_env_file(tmp_path / ".env") == [] and "RESILINK_T_C" not in os.environ
