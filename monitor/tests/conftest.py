"""Tests never consult live credentials or use the network."""

import httpx
import pytest


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def block(*args, **kwargs):
        pytest.fail("Unexpected real HTTP request")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", block)
    for key in ("LLM_API_BASE", "LLM_API_KEY", "LLM_MODEL", "CONGRESS_API_KEY", "NYT_API_KEY"):
        monkeypatch.setenv(key, "")
