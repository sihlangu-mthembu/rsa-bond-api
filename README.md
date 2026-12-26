# rsa-bond-api

![tests](https://github.com/sihlangu-mthembu/rsa-bond-api/actions/workflows/tests.yml/badge.svg)

A REST API for South African government bond analytics, built with **FastAPI**, stored in **PostgreSQL** (or SQLite with no setup) and packaged with **Docker**. It serves coupon schedules, accrued interest, prices and yields from the [rsa-bond-calculator](https://github.com/sihlangu-mthembu/rsa-bond-calculator) library, stores yield quotes in a database, and returns the South African Reserve Bank repo rate on any date since March 2023, with a source for every figure.

## Endpoints

| Method | Path | What it does |
| --- | --- | --- |
| GET | `/health` | Health check, and which database is in use |
| GET | `/bonds` | All bonds, sorted by maturity |
| GET | `/bonds/{code}` | One bond's coupon, maturity and coupon dates |
| GET | `/bonds/{code}/schedule?settle=YYYY-MM-DD` | Remaining cash flows per R100 (`422` if matured) |
| GET | `/bonds/{code}/price?settle=…&ytm=8.9` | Accrued interest, clean/all-in price, modified duration, convexity, and BPV |
| GET | `/bonds/{code}/yield?settle=…&price=97.5` | Yield from a clean price |
| POST | `/portfolio/price` | Batch-price a bond portfolio with total market value, DV01, and value-weighted duration/convexity |
| GET | `/ilbs` | All South African government inflation-linked bonds (ILBs) |
| GET | `/ilbs/{code}/price?settle=…&real_ytm=4.5&ref_cpi=102` | Real and nominal clean/all-in ILB price, index ratio, real duration, and nominal BPV |
| POST | `/quotes` | Save a yield quote (the clean price is calculated and stored) |
| GET | `/quotes?code=R2032&limit=100&offset=0` | List saved quotes newest-first with pagination |
| GET | `/quotes/{id}` | One quote |
| DELETE | `/quotes/{id}` | Delete a quote |
| GET | `/rates/repo` | Latest SARB repo rate and prime, with the decision that set it |
| GET | `/rates/repo?on=2025-06-01` | The repo rate in force on a date |
| GET | `/rates/repo/history` | Every repo rate change since March 2023, each with a source link |

Interactive documentation is generated automatically at `/docs`.

**Live API:** https://rsa-bond-api.onrender.com/docs (free host: the first request after a quiet spell takes about a minute while it wakes up).

Example:

```bash
$ curl "http://127.0.0.1:8000/bonds/R2032/price?settle=2026-11-09&ytm=8.9"
{"code":"R2032","settle":"2026-11-09","ytm_percent":8.9,"ex_coupon":false,
 "accrued_interest":0.90411,"clean_price":97.251358,"all_in_price":98.155467,
 "modified_duration":4.216683,"convexity":22.185013,"bpv":0.041389}
```

## Run it

```bash
pip install -r requirements-dev.txt
uvicorn app.main:app --reload        # http://127.0.0.1:8000/docs
pytest -q                            # 22 tests, on SQLite
```

With Docker:

```bash
docker build -t rsa-bond-api .
docker run -p 8000:8000 rsa-bond-api
```

With PostgreSQL (Docker Compose starts the database and the API together, and quotes survive restarts):

```bash
docker compose up --build             # http://localhost:8000/docs
```

To run the tests against PostgreSQL, point `TEST_DATABASE_URL` at an empty database:

```bash
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/bonds pytest -q
```

## Design notes

- **Validation:** Pydantic models reject bad input with a 422 (a malformed date, a yield of 500%). Unknown bond codes return 404.
- **Database:** if `DATABASE_URL` is set, quotes go to PostgreSQL through `psycopg` 3; otherwise to SQLite through Python's built-in `sqlite3` (file path from `BOND_API_DB`, with `busy_timeout`, one-time schema initialization, read-only query connections, and composite index `idx_quotes_code_id` on `(code, id DESC)`). Both run the same parameterised SQL (no string-built queries), so the switch lives in one small wrapper in `app/db.py`. CI runs the full test suite against both.
- **Repo rate data:** `app/rates.py` holds every Monetary Policy Committee decision that changed the rate since March 2023, each with the news report it was checked against and a `DATA_AS_OF` date. It is reference data, not a live feed: after each MPC meeting, add a row and bump the date. Dates after `DATA_AS_OF` return 422 rather than a possibly stale answer. Prime is shown as repo + 3.5 points, the South African convention.
- **CORS** is open so a browser front end on another domain can call the API.
- **CI** runs the linter, mypy and the tests on Python 3.10 and 3.12, runs the tests again against a PostgreSQL 16 service container, and builds the Docker image on every push.
- **Pricing convention:** Nominal SAGB prices and yields follow the JSE / BESA formula via `rsabond`; portfolio market values tie out to the published 6-decimal `all_in_price` per R100.

## Real-data evaluation (South African National Treasury auctions, 2024–2026)

Pre-registered in [`real/PLAN.md`](real/PLAN.md) and scored once after code freeze (`d0c6f2e`) in [`real/RESULT.md`](real/RESULT.md) (**4/5 marks passed**):

- **284/284** unseen 2024–2026 SAGB auction rows across 8 bonds: `0` 500s, `max |all_in - (clean + accrued)| = 1.00e-06`, `max round-trip ytm error = 0.00e+00`, `284/284` positive duration/convexity/BPV.
- **102/102** multi-bond auction dates on `POST /portfolio/price`: `R0.0000` difference vs sum of individual `/price` calls and `102/102` DV01 agreement with `+/- 1bp` central finite differences (`< 0.5%`).
- **5/5** SA ILBs listed and matching `rsabond.ilb_price()` (`max_all_in_err = 4.83e-07`).
- **200/200** real auction quotes persisted (incl. 6 concurrent SQLite threads, `0` lock errors), indexed via `idx_quotes_code_id`, averaging `2.358ms` per DB query (missed the `< 2.0ms` mark because `connect()` opens/closes per request on Windows NTFS).
- **5/5** adversarial boundary canaries return `422`; `22/22` pytest passed, `ruff = 0`, `mypy = 0`.

## Deploying (free)

On [Render](https://render.com): New → Web Service → connect this repo → it detects the Dockerfile → deploy. The free tier sleeps when idle and does not keep the SQLite file between restarts. For persistent quotes, create a Render PostgreSQL database and set the web service's `DATABASE_URL` to its connection string; no code change is needed. (Check Render's current terms for free databases before relying on one.)

## About

Built with AI assistance (Claude) by Sihlangu Mthembu. See `WALKTHROUGH.md` for a file-by-file explanation.
