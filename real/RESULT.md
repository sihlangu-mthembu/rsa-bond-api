# Real South African National Treasury auction evaluation — results

- **Plan:** [`real/PLAN.md`](PLAN.md) (committed at `c5e3699` before scoring the held-back split)
- **Frozen code commit:** `d0c6f2e`
- **Data:** Official South African National Treasury fixed-rate bond auction clearing yields loaded via `rsabond.load_auctions(fields=["yield"])` (filtered to bonds in `rsabond.BONDS` with `auction_date < maturity`)
  - Building split (2010–2023): **1,163** auction rows across **9** SAGBs (`420` multi-bond auction dates)
  - Held-back split (2024–2026, scored once after code freeze): **284** auction rows across **8** SAGBs (`102` multi-bond auction dates)
- **Reproduce command:** `python -u scripts/real_eval.py held`

## Scorecard (4 / 5 marks passed on frozen commit `d0c6f2e`)

| Mark | Pre-registered target (`real/PLAN.md`) | Held-back 2024–2026 result (`d0c6f2e`) | Result |
| --- | --- | --- | --- |
| **1. HTTP price/yield round-trip & risk metrics** | 100% of 2024–2026 rows `200 OK`, `\|all_in - (clean + accrued)\| <= 1e-5`, positive `modified_duration`/`convexity`/`bpv`, round-trip `<= 1e-4` pp, `0` 500s | **284/284** rows across 8 SAGBs: `500s = 0`, `max_add_err = 1.00e-06`, `max_ytm_err = 0.00e+00`, `risk_ok = 284/284` (`24.66s`) | **PASS** |
| **2. Batch portfolio valuation & numerical DV01** | All 2024–2026 dates with `>= 2` bonds: `POST /portfolio/price` matches sum of individual `/price` calls within `1e-3` rand; portfolio DV01 matches `+/- 1bp` numerical bump within `0.5%` on 100% of dates | **102/102** dates: `max_mv_diff = R0.0000`, `dv01_match = 102/102` (100%) | **PASS** |
| **3. SA Inflation-Linked Bond endpoints** | Lists all 5 ILBs (`GET /ilbs`) and matches `rsabond.ilb_price()` to `1e-6` (`GET /ilbs/{code}/price`) | **5/5** ILBs listed, `max_all_in_err = 4.83e-07` (`< 1e-6`) | **PASS** |
| **4. Concurrent quote persistence & indexed lookup** | Persist 200 real 2024–2026 quotes (incl. concurrent SQLite writes) with `0` lock errors, 100% exact retrieval, uses `idx_quotes_code_id`, and `< 2ms` per query | `inserted = 200/200` (`0` lock errors), `uses_idx = True` (`SEARCH quotes USING INDEX idx_quotes_code_id (code=?)`), **`avg_db_query = 2.358ms`** (`avg_http_query = 16.33ms` via `TestClient`) | **MISS** |
| **5. Adversarial boundary validation & CI hygiene** | Matured `/schedule`, `price=inf`, `price=-1`, blank `source`, future repo date all `422` (`0` 500s); `ruff = 0`, `mypy = 0`, all 18 existing tests unmodified + new tests pass | All 5 canaries returned `422` (`0` 500s); `ruff = 0`, `mypy = 0`, **22/22** tests passed (18 existing unmodified + 4 new) | **PASS** |

## Honest analysis of the Mark 4 miss and what the building split caught

1. **Why Mark 4 missed by `0.358ms` (`2.358ms` vs `< 2.0ms`):**
   - `EXPLAIN QUERY PLAN` confirmed SQLite uses the composite index: `SEARCH quotes USING INDEX idx_quotes_code_id (code=?)`, and `200/200` inserts (100 sequential HTTP + 100 across 6 concurrent threads) succeeded with zero `database is locked` errors.
   - During the building split, benchmarking exposed a major Windows SQLite trap: enabling `PRAGMA journal_mode = WAL` with a per-request `connect()` / `close()` pattern caused **18.54ms** per read query because SQLite checkpoints and unlinks `-wal`/`-shm` whenever the last connection closes. Dropping per-request WAL and skipping `commit()` on read-only queries cut SQLite read latency **~7.9x** (to `1.87ms` in standalone microbenchmark and `2.358ms` in the full held-back run).
   - Reaching `< 0.5ms` consistently (`0.42ms` DELETE / `0.23ms` WAL measured on persistent connections) requires a pooled or long-lived DB connection rather than per-request `sqlite3.connect()` / `close()`, which was not changed after opening the held-back split.
   - Note on `TestClient` overhead: FastAPI's in-process `TestClient` adds ~16–18ms per HTTP call on Windows even on `GET /health` (`18.68ms` baseline).
2. **Building-split rounding fix (caught before freeze):**
   - On the 2010–2023 building split (`1,163` rows, `420` multi-bond dates), `POST /portfolio/price` initially differed from the sum of individual `GET /bonds/{code}/price` responses by up to `R0.1400` on R10m face because `/price` returns 6-decimal `all_in_price` while `/portfolio/price` used unrounded 15-decimal `all_in_price`. Aligning `/portfolio/price` to compute position market value from the published 6-decimal `all_in_price` (`round(aip, 6) * face / 100`, rounded to cents) brought the held-back discrepancy to **`R0.0000`** across all 102 dates while keeping `102/102` DV01 finite-difference agreement.
3. **Teardown note on Windows:**
   - During the single-shot held-back run on `d0c6f2e`, `scripts/real_eval.py` printed all 5 marks cleanly and then hit `PermissionError [WinError 32]` during `TemporaryDirectory` cleanup because Python's `with sqlite3.connect(...) as raw_con:` context manager commits rather than closing the `EXPLAIN QUERY PLAN` handle. `raw_con.close()` was added to `scripts/real_eval.py` afterwards (no changes to `app/`).

## Reference: building split (2010–2023) before final polish

- `1,163` real SA Treasury auction rows across `9` SAGBs: `500s = 0`, `max_add_err = 1.00e-06`, `max_ytm_err = 0.00e+00`, `risk_ok = 1163/1163` (`118.26s`), `dv01_match = 420/420`, ILBs `5/5` (`max_all_in_err = 4.83e-07`), concurrent inserts `200/200`.
