# Does rsa-bond-api hold up on real South African National Treasury bond auctions (2010–2026), portfolio DV01 valuation, ILBs, and concurrent quote persistence? The plan, written before anything was run

Date: 26 December 2026.

## 1. Real market data (South African National Treasury bond auctions via `rsabond`)

**Data.** Official South African National Treasury nominal fixed-rate bond auction clearing yields loaded via `rsabond.load_auctions(fields=["yield"])` (filtered to bonds present in `rsabond.BONDS` with `auction_date < maturity`):
- *Building split:* Auction dates **2010–2023** — used to verify HTTP pricing, risk metrics, portfolio valuation, and SQLite indexing.
- *Held-back split (not scored through the API until the code is frozen and committed):* Auction dates **2024–2026**.

## 2. Suspected faults & gaps (found by reading `app/main.py`, `app/db.py`, `app/schemas.py`, `app/rates.py` at `3d47672`)

1. **Missing fixed-income risk analytics on `/bonds/{code}/price` & no portfolio valuation endpoint:** `rsabond` computes JSE `modified_duration`, `convexity`, and `bpv` (DV01), but `PriceOut` omits them, and pricing a portfolio requires N separate HTTP calls with no aggregated DV01/duration/convexity.
2. **No Inflation-Linked Bond (ILB) endpoints:** `rsabond` ships all five SA government ILBs (`I2029`, `I2033`, `I2038`, `I2046`, `I2050`) with CPI index ratios and real-yield pricing, but `rsa-bond-api` exposes nominal bonds only.
3. **Inconsistent post-maturity & boundary validation:** `GET /bonds/{code}/schedule` silently returns `200 OK` with `cash_flows: []` for matured dates while `/price`, `/yield`, and `POST /quotes` return `422`; `read_yield` accepts `price=inf` without an upper bound (`lt=1000`); `QuoteIn.source` accepts blank whitespace.
4. **SQLite concurrency & indexing gaps in `app/db.py`:** `quotes` has no index on `(code, id DESC)`, and SQLite never sets `busy_timeout` or WAL mode, risking `database is locked` under concurrent writes.
5. **Outdated API description & unrounded prime arithmetic:** App description still claims prices only approximate JSE formulas even though `rsabond` uses exact JSE pricing; `prime_rate_percent` adds floats without rounding.

## 3. Marks (held-back 2024–2026 real SA Treasury auctions over HTTP, scored once after code freeze)

1. **100% HTTP price/yield round-trip & risk accuracy on 2024–2026 Treasury auctions:** Every unseen 2024–2026 SAGB auction row returns `200 OK` on `GET /bonds/{code}/price` and `GET /bonds/{code}/yield`, satisfies `|all_in - (clean + accrued)| <= 1e-5`, returns positive `modified_duration`, `convexity`, and `bpv`, and round-trips `clean_price -> ytm_percent` within **`1e-4`** percentage points on **100%** of rows (`0` 500s).
2. **Batch portfolio valuation & numerical DV01 cross-check (`POST /portfolio/price`):** Across all held-back 2024–2026 auction dates with `>= 2` bonds sold, `POST /portfolio/price` matches the sum of individual `/price` calls within **`1e-3` rand**, and aggregated portfolio DV01 matches an independent `+/- 1bp` numerical bump of `POST /portfolio/price` within **`0.5%`** on **100%** of dates.
3. **SA Inflation-Linked Bond endpoints (`GET /ilbs`, `GET /ilbs/{code}/price`):** Lists all 5 ILBs and matches `rsabond.ilb_price()` to **`1e-6`** on real 2024–2026 dates (and rejects matured or unsupported-CPI dates with `422`).
4. **Quote persistence, filtered lookup speed & concurrent writes:** Persisting **200 real 2024–2026 auction quotes** via `POST /quotes` (including concurrent threads against SQLite) produces **0** `database is locked` errors, `100%` exact quote retrieval, and `GET /quotes?code=...` uses `idx_quotes_code_id` in under **2ms** per query.
5. **Adversarial boundary validation & CI hygiene:** Post-maturity `/schedule`, `price=inf`/`price=-1`, blank `source`, and invalid repo dates all return `422` (never `500`); `ruff check .` = **0 errors**, `mypy --ignore-missing-imports app` = **0 errors**, and all 18 existing tests pass unmodified plus new tests.

## 4. Canaries (must fail if broken)

- `GET /bonds/R2032/schedule?settle=2032-03-31` (matured) MUST return `422`.
- `GET /bonds/R2032/yield?settle=2026-11-09&price=inf` MUST return `422` (not `500`).
- `POST /quotes` with `"source": "   "` MUST return `422`.
- `POST /portfolio/price` DV01 MUST agree with `+/- 1bp` central finite difference to `< 0.5%`.
- `GET /ilbs/I2038/price?settle=2025-06-15&real_ytm=4.5` MUST return `200` with `index_ratio > 1` and `all_in_price > clean_price` (when cum-coupon).

## 5. What this plan will not test

- Live PostgreSQL 16 service container (validated in CI; all SQL changes in `app/db.py` remain 100% PostgreSQL + SQLite compatible).
- Live SARB website scraping (`app/rates.py` remains an audited, source-linked reference table by design).
