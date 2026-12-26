"""Production-grade API tests: risk metrics, portfolio DV01, ILBs, pagination, concurrency, and boundary checks."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("BOND_API_DB", str(tmp_path / "prod.db"))
    from app.main import app
    return TestClient(app)


def test_price_includes_risk_metrics_and_schedule_rejects_matured_bonds(api_client):
    r = api_client.get("/bonds/R2032/price", params={"settle": "2026-11-09", "ytm": 8.9})
    assert r.status_code == 200
    body = r.json()
    assert body["modified_duration"] > 3.5
    assert body["convexity"] > 15.0
    assert body["bpv"] > 0.03

    # Post-maturity schedule must return 422 (previously returned 200 with [])
    assert api_client.get("/bonds/R2032/schedule", params={"settle": "2032-03-31"}).status_code == 422
    # Non-finite / extreme price and blank source must return 422 (never 500)
    assert api_client.get("/bonds/R2032/yield", params={"settle": "2026-11-09", "price": "inf"}).status_code == 422
    assert api_client.get("/bonds/R2032/yield", params={"settle": "2026-11-09", "price": -5}).status_code == 422
    assert api_client.post(
        "/quotes", json={"code": "R2032", "settle": "2026-11-09", "ytm_percent": 8.9, "source": "   "}
    ).status_code == 422


def test_portfolio_valuation_and_numerical_dv01_match(api_client):
    positions = [
        {"code": "R2030", "settle": "2026-11-09", "ytm_percent": 8.5, "face": 10_000_000},
        {"code": "R2035", "settle": "2026-11-09", "ytm_percent": 9.75, "face": 15_000_000},
        {"code": "R2040", "settle": "2026-11-09", "ytm_percent": 10.6, "face": 5_000_000},
    ]
    r0 = api_client.post("/portfolio/price", json={"positions": positions})
    assert r0.status_code == 200
    p0 = r0.json()
    assert p0["total_face"] == 30_000_000.0
    assert p0["total_market_value"] == pytest.approx(sum(x["market_value"] for x in p0["positions"]), abs=0.02)

    # Independent +/- 1bp central finite difference check on total_market_value
    up = api_client.post(
        "/portfolio/price",
        json={"positions": [{**x, "ytm_percent": x["ytm_percent"] + 0.01} for x in positions]},
    ).json()["total_market_value"]
    dn = api_client.post(
        "/portfolio/price",
        json={"positions": [{**x, "ytm_percent": x["ytm_percent"] - 0.01} for x in positions]},
    ).json()["total_market_value"]
    num_dv01 = (dn - up) / 2.0
    assert abs(p0["total_dv01"] - num_dv01) / abs(num_dv01) < 0.005


def test_ilb_list_and_pricing_endpoints(api_client):
    ilbs = api_client.get("/ilbs")
    assert ilbs.status_code == 200
    codes = [b["code"] for b in ilbs.json()]
    assert codes == ["I2029", "I2033", "I2038", "I2046", "I2050"]

    r = api_client.get("/ilbs/I2038/price", params={"settle": "2025-06-15", "real_ytm": 4.5, "ref_cpi": 102.0})
    assert r.status_code == 200
    body = r.json()
    assert body["index_ratio"] > 1.8
    assert body["all_in_price"] > body["clean_price"]
    assert body["real_modified_duration"] > 8.0
    r_404 = api_client.get(
        "/ilbs/I9999/price", params={"settle": "2025-06-15", "real_ytm": 4.5, "ref_cpi": 102.0},
    )
    assert r_404.status_code == 404
    r_422 = api_client.get(
        "/ilbs/I2038/price", params={"settle": "2040-01-01", "real_ytm": 4.5, "ref_cpi": 102.0},
    )
    assert r_422.status_code == 422


def test_concurrent_sqlite_quote_writes_and_pagination(api_client):
    from app import db

    # Concurrent SQLite writes across threads must never hit 'database is locked'
    def write_one(i: int) -> int:
        row = db.insert_quote("R2032", "2026-11-09", 8.5 + (i % 10) * 0.05, 97.5, f"t{i}")
        return int(row["id"])

    with ThreadPoolExecutor(max_workers=6) as ex:
        ids = list(ex.map(write_one, range(24)))
    assert len(set(ids)) == 24

    page1 = api_client.get("/quotes", params={"code": "R2032", "limit": 10, "offset": 0}).json()
    page2 = api_client.get("/quotes", params={"code": "R2032", "limit": 10, "offset": 10}).json()
    assert len(page1) == 10 and len(page2) == 10
    assert {q["id"] for q in page1}.isdisjoint({q["id"] for q in page2})
