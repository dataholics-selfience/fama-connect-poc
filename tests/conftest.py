"""Shared fixtures. 'Today' is pinned so every date in every test is reproducible."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from fama_poc.app import create_app
from fama_poc.config import Settings
from fama_poc.runtime import build_runtime

TODAY = date(2026, 12, 9)  # a Wednesday
STANDARD = "500 thermos bottles, 2-color logo, delivery in 3 weeks"


@pytest.fixture()
def rt():
    return build_runtime(Settings(as_of=TODAY))


@pytest.fixture()
def client(rt):
    return TestClient(create_app(runtime=rt))


@pytest.fixture()
def quote(client):
    def _q(message: str = STANDARD, **kw) -> dict:
        r = client.post("/v1/quotes", json={"message": message, **kw})
        assert r.status_code == 200, r.text
        return r.json()
    return _q
