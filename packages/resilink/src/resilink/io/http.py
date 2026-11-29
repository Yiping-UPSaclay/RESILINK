"""The lab's HTTP client identity, shared by the open-data connectors and the document corpus.

The user agent names the lab and nothing about the person running it (no e-mail, no account)."""

from __future__ import annotations

import httpx

USER_AGENT = "resilink-lab/0.1 (research; open-data client)"


def http_client(timeout: float = 120) -> httpx.Client:
    return httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": USER_AGENT})
