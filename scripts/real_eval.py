"""Reproducible real-market HTTP evaluation for rsa-bond-api on South African National Treasury auctions (2010-2026).

Follows real/PLAN.md:
- building split: 2010-2023 usable SAGB auction clearing yields
- held split:     2024-2026 usable SAGB auction clearing yields

Usage:
    python scripts/real_eval.py building
    python scripts/real_eval.py held
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from fastapi.testclient import TestClient
from rsabond import BONDS, IL_BONDS, ilb_price, load_auctions

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))


def main() -> None:
    split = sys.argv[1]
    assert split in ("building", "held")

    ds = load_auctions(fields=["yield"])
    rows: list[tuple[str, date, float]] = []
    for r in ds.rows:
        code = (r.get("bond") or "").strip().upper()
        raw_y = (r.get("clearing_yield") or "").strip()
        raw_d = (r.get("auction_date") or "").strip()
        if code not in BONDS or not raw_y or not raw_d:
            continue
        dt = date.fromisoformat(raw_d)
        ytm = float(raw_y)
        b = BONDS[code]
        if dt >= b.maturity:
            continue
        in_split = (dt.year <= 2023) if split == "building" else (dt.year >= 2024)
        if in_split:
            rows.append((code, dt, ytm))

    n_bonds = len({code for code, _, _ in rows})
    print(f"Split={split}: {len(rows)} real SA National Treasury auction rows across {n_bonds} SAGBs", flush=True)

    with tempfile.TemporaryDirectory() as td:
        os.environ.pop("DATABASE_URL", None)
        os.environ["BOND_API_DB"] = str(pathlib.Path(td) / "eval.db")
        from app import db
        from app.main import app

        client = TestClient(app)

        # MARK 1: HTTP price/yield round-trip & risk metrics on every real Treasury auction row
        t0 = time.perf_counter()
        max_add_err = 0.0
        max_ytm_err = 0.0
        risk_ok = 0
        http_500 = 0
        by_date: dict[date, list[tuple[str, date, float, float]]] = defaultdict(list)

        for code, dt, ytm in rows:
            p_resp = client.get(
                f"/bonds/{code}/price",
                params={"settle": dt.isoformat(), "ytm": ytm},
            )
            if p_resp.status_code != 200:
                http_500 += 1
                continue
            p = p_resp.json()
            by_date[dt].append((code, dt, ytm, float(p["all_in_price"])))
            max_add_err = max(max_add_err, abs(p["all_in_price"] - (p["clean_price"] + p["accrued_interest"])))
            if p["modified_duration"] > 0 and p["convexity"] > 0 and p["bpv"] > 0:
                risk_ok += 1

            y_resp = client.get(
                f"/bonds/{code}/yield",
                params={"settle": dt.isoformat(), "price": p["clean_price"]},
            )
            if y_resp.status_code != 200:
                http_500 += 1
                continue
            max_ytm_err = max(max_ytm_err, abs(y_resp.json()["ytm_percent"] - ytm))
        t_rt = time.perf_counter() - t0
        print(
            f"MARK 1 (HTTP price/yield round-trip, {len(rows)} rows): 500s={http_500}, "
            f"max_add_err={max_add_err:.2e}, max_ytm_err={max_ytm_err:.2e}, "
            f"risk_ok={risk_ok}/{len(rows)} ({t_rt:.2f}s)",
            flush=True,
        )

        # MARK 2: Batch portfolio valuation & numerical DV01 cross-check
        multi_dates = [(d, rs) for d, rs in sorted(by_date.items()) if len(rs) >= 2]
        max_mv_diff = 0.0
        dv01_ok = 0
        for d, rs in multi_dates:
            positions = [
                {"code": code, "settle": d.isoformat(), "ytm_percent": ytm, "face": 10_000_000.0}
                for code, _, ytm, _ in rs
            ]
            p0 = client.post("/portfolio/price", json={"positions": positions}).json()
            indiv_mv = sum(aip * 100_000.0 for _, _, _, aip in rs)
            max_mv_diff = max(max_mv_diff, abs(p0["total_market_value"] - indiv_mv))
            up = client.post(
                "/portfolio/price",
                json={"positions": [{**x, "ytm_percent": x["ytm_percent"] + 0.01} for x in positions]},
            ).json()["total_market_value"]
            dn = client.post(
                "/portfolio/price",
                json={"positions": [{**x, "ytm_percent": x["ytm_percent"] - 0.01} for x in positions]},
            ).json()["total_market_value"]
            num_dv01 = (dn - up) / 2.0
            if abs(p0["total_dv01"] - num_dv01) / max(abs(num_dv01), 1e-9) < 0.005:
                dv01_ok += 1
        print(
            f"MARK 2 (portfolio valuation & DV01, {len(multi_dates)} dates): "
            f"max_mv_diff=R{max_mv_diff:.4f}, dv01_match={dv01_ok}/{len(multi_dates)}",
            flush=True,
        )

        # MARK 3: ILB endpoints vs rsabond.ilb_price
        ilb_list = client.get("/ilbs").json()
        max_ilb_err = 0.0
        for code, b in IL_BONDS.items():
            ref = ilb_price(b, date(2025, 6, 15), 0.045, 102.0)
            got = client.get(
                f"/ilbs/{code}/price",
                params={"settle": "2025-06-15", "real_ytm": 4.5, "ref_cpi": 102.0},
            ).json()
            max_ilb_err = max(max_ilb_err, abs(got["all_in_price"] - ref.all_in_price))
        print(f"MARK 3 (ILBs): listed={len(ilb_list)}/{len(IL_BONDS)}, max_all_in_err={max_ilb_err:.2e}", flush=True)

        # MARK 4: HTTP quote inserts + concurrent SQLite writes + indexed query latency
        sample = rows[:200]
        http_ok = 0
        for code, dt, ytm in sample[:100]:
            payload = {"code": code, "settle": dt.isoformat(), "ytm_percent": ytm, "source": "treasury"}
            if client.post("/quotes", json=payload).status_code == 201:
                http_ok += 1

        def _insert_db(row: tuple[str, date, float]) -> int:
            code, dt, ytm = row
            return int(db.insert_quote(code, dt.isoformat(), ytm, 98.0, "treasury_conc")["id"])

        with ThreadPoolExecutor(max_workers=6) as ex:
            conc_ids = list(ex.map(_insert_db, sample[100:]))
        inserted_ok = http_ok + len(set(conc_ids))

        import sqlite3

        raw_con = sqlite3.connect(os.environ["BOND_API_DB"])
        try:
            plan = raw_con.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM quotes WHERE code = ? ORDER BY id DESC LIMIT 50 OFFSET 0",
                (sample[0][0],),
            ).fetchall()
        finally:
            raw_con.close()
        uses_idx = any("idx_quotes_code_id" in str(p) for p in plan)

        n_db = 200
        t_db0 = time.perf_counter()
        for _ in range(n_db):
            got_rows = db.list_quotes(sample[0][0], 50)
            assert len(got_rows) > 0
        ms_per_db = (time.perf_counter() - t_db0) * 1000.0 / n_db

        t_q0 = time.perf_counter()
        n_q = 50
        for _ in range(n_q):
            q_resp = client.get("/quotes", params={"code": sample[0][0], "limit": 50})
            assert q_resp.status_code == 200
        ms_per_http = (time.perf_counter() - t_q0) * 1000.0 / n_q
        print(
            f"MARK 4 (concurrent quotes & index): inserted={inserted_ok}/{len(sample)}, "
            f"uses_idx={uses_idx}, avg_db_query={ms_per_db:.3f}ms, avg_http_query={ms_per_http:.2f}ms",
            flush=True,
        )

        # MARK 5: Adversarial boundary validation canaries
        canaries = {
            "matured_schedule": client.get("/bonds/R2032/schedule", params={"settle": "2032-03-31"}).status_code,
            "yield_price_inf": client.get(
                "/bonds/R2032/yield", params={"settle": "2026-11-09", "price": "inf"},
            ).status_code,
            "yield_price_neg": client.get(
                "/bonds/R2032/yield", params={"settle": "2026-11-09", "price": "-1"},
            ).status_code,
            "blank_source": client.post(
                "/quotes",
                json={"code": "R2032", "settle": "2026-11-09", "ytm_percent": 9.5, "source": "   "},
            ).status_code,
            "future_repo": client.get("/rates/repo", params={"on": "2099-01-01"}).status_code,
        }
        all_422 = all(code == 422 for code in canaries.values())
        print(f"MARK 5 (adversarial canaries): all_422={all_422}, statuses={canaries}", flush=True)


if __name__ == "__main__":
    main()
