"""RSA Bond API: a REST API over the rsabond library, with SQLite or PostgreSQL storage for yield quotes,
portfolio valuation, South African ILB pricing, and a sourced table of SARB repo rate decisions.

Run locally:  uvicorn app.main:app --reload     then open http://127.0.0.1:8000/docs
"""

from datetime import date

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from rsabond import (
    BONDS,
    IL_BONDS,
    accrued_interest,
    all_in_price,
    bpv,
    clean_price,
    convexity,
    get_bond,
    get_ilb,
    ilb_price,
    is_ex_coupon,
    modified_duration,
    schedule,
    yield_from_price,
)

from . import db, rates
from .schemas import (
    BondOut,
    CashFlow,
    ILBondOut,
    ILBPriceOut,
    PortfolioIn,
    PortfolioOut,
    PositionOut,
    PriceOut,
    QuoteIn,
    QuoteOut,
    RepoChangeOut,
    RepoHistoryOut,
    RepoRateOut,
    ScheduleOut,
    YieldOut,
)

app = FastAPI(
    title="RSA Bond API",
    version="0.3.0",
    description="JSE / BESA coupon schedules, accrued interest, clean & all-in prices, yields, modified duration, "
                "convexity, BPV, batch portfolio valuation, inflation-linked bonds (ILBs), quote storage, and "
                "sourced SARB repo rate history.",
)

# Allow a browser front end (Project 3) hosted on another domain to call this API.
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST", "DELETE"], allow_headers=["*"])


def _bond_or_404(code: str):
    try:
        return get_bond(code)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown bond {code!r}") from None


def _ilb_or_404(code: str):
    try:
        return get_ilb(code)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown ILB {code!r}") from None


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "database": db.backend()}


@app.get("/bonds", response_model=list[BondOut])
def list_bonds():
    return [_bond_out(b) for b in sorted(BONDS.values(), key=lambda b: b.maturity)]


@app.get("/bonds/{code}", response_model=BondOut)
def read_bond(code: str):
    return _bond_out(_bond_or_404(code))


@app.get("/bonds/{code}/schedule", response_model=ScheduleOut)
def read_schedule(code: str, settle: date = Query(..., description="Settlement date, YYYY-MM-DD")):
    bond = _bond_or_404(code)
    if settle >= bond.maturity:
        raise HTTPException(status_code=422, detail=f"Settlement date {settle} is on or after maturity {bond.maturity}")
    flows = [CashFlow(date=d, amount=round(a, 6)) for d, a in schedule(bond, settle)]
    return ScheduleOut(code=bond.code, settle=settle, cash_flows=flows)


@app.get("/bonds/{code}/price", response_model=PriceOut)
def read_price(
    code: str,
    settle: date,
    ytm: float = Query(..., gt=-50, lt=100, allow_inf_nan=False, description="Yield in percent"),
):
    bond = _bond_or_404(code)
    if settle >= bond.maturity:
        raise HTTPException(status_code=422, detail=f"Settlement date {settle} is on or after maturity {bond.maturity}")
    y = ytm / 100.0
    try:
        ai = accrued_interest(bond, settle)
        aip = all_in_price(bond, settle, y)
        cln = aip - ai
        md = modified_duration(bond, settle, y)
        conv = convexity(bond, settle, y)
        bpv_val = bpv(bond, settle, y)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return PriceOut(
        code=bond.code,
        settle=settle,
        ytm_percent=ytm,
        ex_coupon=is_ex_coupon(bond, settle),
        accrued_interest=round(ai, 6),
        clean_price=round(cln, 6),
        all_in_price=round(aip, 6),
        modified_duration=round(md, 6),
        convexity=round(conv, 6),
        bpv=round(bpv_val, 6),
    )


@app.get("/bonds/{code}/yield", response_model=YieldOut)
def read_yield(
    code: str,
    settle: date,
    price: float = Query(..., gt=0, lt=1000, allow_inf_nan=False, description="Clean price per R100"),
):
    bond = _bond_or_404(code)
    if settle >= bond.maturity:
        raise HTTPException(status_code=422, detail=f"Settlement date {settle} is on or after maturity {bond.maturity}")
    try:
        y = yield_from_price(bond, settle, price)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return YieldOut(code=bond.code, settle=settle, clean_price=price, ytm_percent=round(y * 100.0, 6))


@app.post("/portfolio/price", response_model=PortfolioOut)
def price_portfolio(portfolio: PortfolioIn):
    """Batch-price a bond portfolio and aggregate market value, DV01, and value-weighted duration/convexity."""
    out_positions: list[PositionOut] = []
    total_face = 0.0
    total_mv = 0.0
    total_dv01 = 0.0
    weighted_md_num = 0.0
    weighted_conv_num = 0.0

    for pos in portfolio.positions:
        bond = _bond_or_404(pos.code)
        if pos.settle >= bond.maturity:
            raise HTTPException(
                status_code=422,
                detail=f"{bond.code}: settlement date {pos.settle} is on or after maturity {bond.maturity}",
            )
        y = pos.ytm_percent / 100.0
        try:
            ai = accrued_interest(bond, pos.settle)
            aip = all_in_price(bond, pos.settle, y)
            cln = aip - ai
            md = modified_duration(bond, pos.settle, y)
            conv = convexity(bond, pos.settle, y)
            bpv_val = bpv(bond, pos.settle, y)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=f"{bond.code}: {e}") from None

        aip_r = round(aip, 6)
        mv = round(aip_r * (pos.face / 100.0), 2)
        pos_dv01 = bpv_val * (pos.face / 100.0)
        total_face += pos.face
        total_mv += mv
        total_dv01 += pos_dv01
        weighted_md_num += mv * md
        weighted_conv_num += mv * conv
        out_positions.append(PositionOut(
            code=bond.code,
            settle=pos.settle,
            ytm_percent=pos.ytm_percent,
            face=pos.face,
            ex_coupon=is_ex_coupon(bond, pos.settle),
            accrued_interest=round(ai, 6),
            clean_price=round(cln, 6),
            all_in_price=aip_r,
            market_value=mv,
            dv01=round(pos_dv01, 4),
            modified_duration=round(md, 6),
            convexity=round(conv, 6),
        ))

    w_md = weighted_md_num / total_mv if total_mv > 0 else 0.0
    w_conv = weighted_conv_num / total_mv if total_mv > 0 else 0.0
    return PortfolioOut(
        positions=out_positions,
        total_face=round(total_face, 2),
        total_market_value=round(total_mv, 2),
        total_dv01=round(total_dv01, 4),
        weighted_modified_duration=round(w_md, 6),
        weighted_convexity=round(w_conv, 6),
    )


@app.get("/ilbs", response_model=list[ILBondOut])
def list_ilbs():
    return [_ilb_out(b) for b in sorted(IL_BONDS.values(), key=lambda b: b.maturity)]


@app.get("/ilbs/{code}/price", response_model=ILBPriceOut)
def read_ilb_price(
    code: str,
    settle: date,
    real_ytm: float = Query(..., gt=-20, lt=50, allow_inf_nan=False, description="Real yield in percent"),
    ref_cpi: float = Query(
        ..., gt=0, lt=10000, allow_inf_nan=False, description="Daily Reference CPI (Dec 2024 = 100)",
    ),
):
    bond = _ilb_or_404(code)
    if settle >= bond.maturity:
        raise HTTPException(status_code=422, detail=f"Settlement date {settle} is on or after maturity {bond.maturity}")
    try:
        px = ilb_price(bond, settle, real_ytm / 100.0, ref_cpi)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return ILBPriceOut(
        code=px.bond,
        settle=px.settle,
        real_ytm_percent=real_ytm,
        ref_cpi=round(px.ref_cpi, 6),
        base_cpi=round(px.base_cpi, 6),
        index_ratio=round(px.index_ratio, 6),
        ex_coupon=px.ex_coupon,
        real_clean_price=round(px.real_clean, 6),
        real_all_in_price=round(px.real_all_in, 6),
        accrued_interest=round(px.accrued_interest, 6),
        clean_price=round(px.clean_price, 6),
        all_in_price=round(px.all_in_price, 6),
        real_modified_duration=round(px.real_modified_duration, 6),
        nominal_bpv=round(px.nominal_bpv, 6),
        index_source=px.index_source,
    )


@app.post("/quotes", response_model=QuoteOut, status_code=201)
def create_quote(quote: QuoteIn):
    bond = _bond_or_404(quote.code)
    if quote.settle >= bond.maturity:
        raise HTTPException(
            status_code=422,
            detail=f"Settlement date {quote.settle} is on or after maturity {bond.maturity}",
        )
    price = clean_price(bond, quote.settle, quote.ytm_percent / 100.0)
    return db.insert_quote(bond.code, quote.settle.isoformat(), quote.ytm_percent, round(price, 6), quote.source)


@app.get("/quotes", response_model=list[QuoteOut])
def read_quotes(
    code: str | None = None,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    return db.list_quotes(code.upper() if code else None, limit, offset)


@app.get("/quotes/{quote_id}", response_model=QuoteOut)
def read_quote(quote_id: int):
    q = db.get_quote(quote_id)
    if q is None:
        raise HTTPException(status_code=404, detail="Quote not found")
    return q


@app.delete("/quotes/{quote_id}", status_code=204)
def remove_quote(quote_id: int):
    if not db.delete_quote(quote_id):
        raise HTTPException(status_code=404, detail="Quote not found")


@app.get("/rates/repo", response_model=RepoRateOut)
def read_repo_rate(on: date | None = Query(None, description="Date, YYYY-MM-DD; omit for the latest decision")):
    """The SARB repo rate (and prime) in force on a date, with the decision that set it and its source."""
    if on is not None and on > rates.DATA_AS_OF:
        raise HTTPException(
            status_code=422,
            detail=f"Repo rate data is only checked up to {rates.DATA_AS_OF.isoformat()}",
        )
    try:
        change = rates.rate_on(on or rates.DATA_AS_OF)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return RepoRateOut(
        on=on,
        repo_rate_percent=change.rate_percent,
        prime_rate_percent=round(change.rate_percent + rates.PRIME_SPREAD, 4),
        decision=_change_out(change),
        data_as_of=rates.DATA_AS_OF,
    )


@app.get("/rates/repo/history", response_model=RepoHistoryOut)
def read_repo_history():
    """Every repo rate change in the table, oldest first. Meetings that left the rate unchanged are omitted."""
    return RepoHistoryOut(
        data_as_of=rates.DATA_AS_OF,
        note="Changes only; decisions that held the rate are omitted. Official figures: https://www.resbank.co.za",
        changes=[_change_out(c) for c in rates.REPO_CHANGES],
    )


def _change_out(c: rates.RepoChange) -> RepoChangeOut:
    return RepoChangeOut(
        announced=c.announced,
        repo_rate_percent=c.rate_percent,
        change_bp=rates.change_bp(c),
        source=c.source,
    )


def _bond_out(b) -> BondOut:
    return BondOut(
        code=b.code,
        coupon_percent=round(b.coupon * 100, 4),
        maturity=b.maturity,
        coupon_dates=[f"{d:02d}/{m:02d}" for m, d in b.coupon_days],
    )


def _ilb_out(b) -> ILBondOut:
    return ILBondOut(
        code=b.code,
        real_coupon_percent=round(b.real_coupon * 100, 4),
        maturity=b.maturity,
        coupon_dates=[f"{d:02d}/{m:02d}" for m, d in b.coupon_days],
        base_cpi=round(b.base_cpi, 6),
        base_cpi_basis=b.base_cpi_basis,
        index_source=b.index_source,
    )
