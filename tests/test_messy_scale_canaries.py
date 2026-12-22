"""Adversarial matured-bond settlement and API boundary canary tests for rsa-bond-api."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("BOND_API_DB", str(tmp_path / "canary.db"))
    from app.main import app
    return TestClient(app)


def test_matured_bond_settlement_returns_422_not_zero_price(api_client):
    # R2032 matures 2032-03-31; settling on or after maturity must be 422
    r_price = api_client.get("/bonds/R2032/price", params={"settle": "2032-03-31", "ytm": 9.0})
    assert r_price.status_code == 422
    assert "maturity" in r_price.json()["detail"].lower()

    r_yield = api_client.get("/bonds/R2032/yield", params={"settle": "2035-01-01", "price": 100.0})
    assert r_yield.status_code == 422

    r_quote = api_client.post("/quotes", json={"code": "R2032", "settle": "2035-01-01", "ytm_percent": 9.0})
    assert r_quote.status_code == 422
