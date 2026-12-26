"""Request and response models. FastAPI uses these to validate input and document the API."""

from datetime import date, datetime

from pydantic import BaseModel, Field, field_validator


class BondOut(BaseModel):
    code: str
    coupon_percent: float
    maturity: date
    coupon_dates: list[str] = Field(description="Interest payment dates as DD/MM")


class CashFlow(BaseModel):
    date: date
    amount: float = Field(description="Cash flow per R100 nominal")


class ScheduleOut(BaseModel):
    code: str
    settle: date
    cash_flows: list[CashFlow]


class PriceOut(BaseModel):
    code: str
    settle: date
    ytm_percent: float
    ex_coupon: bool
    accrued_interest: float
    clean_price: float
    all_in_price: float
    modified_duration: float = Field(description="Modified duration via central 1bp bump on all-in price")
    convexity: float = Field(description="Convexity via central 1bp bump on all-in price")
    bpv: float = Field(description="Basis-point value (Rand change per R100 nominal for -1bp yield drop)")


class YieldOut(BaseModel):
    code: str
    settle: date
    clean_price: float
    ytm_percent: float


class PositionIn(BaseModel):
    code: str = Field(examples=["R2032"])
    settle: date
    ytm_percent: float = Field(gt=-50, lt=100, allow_inf_nan=False, examples=[8.9])
    face: float = Field(gt=0, allow_inf_nan=False, examples=[10_000_000.0])


class PortfolioIn(BaseModel):
    positions: list[PositionIn] = Field(min_length=1, max_length=200)


class PositionOut(BaseModel):
    code: str
    settle: date
    ytm_percent: float
    face: float
    ex_coupon: bool
    accrued_interest: float
    clean_price: float
    all_in_price: float
    market_value: float = Field(description="All-in Rand market value = all_in_price * face / 100")
    dv01: float = Field(description="Rand gain for a -1bp parallel yield drop")
    modified_duration: float
    convexity: float


class PortfolioOut(BaseModel):
    positions: list[PositionOut]
    total_face: float
    total_market_value: float
    total_dv01: float
    weighted_modified_duration: float
    weighted_convexity: float


class ILBondOut(BaseModel):
    code: str
    real_coupon_percent: float
    maturity: date
    coupon_dates: list[str] = Field(description="Interest payment dates as DD/MM")
    base_cpi: float
    base_cpi_basis: str
    index_source: str


class ILBPriceOut(BaseModel):
    code: str
    settle: date
    real_ytm_percent: float
    ref_cpi: float
    base_cpi: float
    index_ratio: float
    ex_coupon: bool
    real_clean_price: float
    real_all_in_price: float
    accrued_interest: float
    clean_price: float
    all_in_price: float
    real_modified_duration: float
    nominal_bpv: float
    index_source: str


class QuoteIn(BaseModel):
    code: str = Field(examples=["R2032"])
    settle: date
    ytm_percent: float = Field(gt=-50, lt=100, allow_inf_nan=False, examples=[8.9])
    source: str = Field(default="manual", min_length=1, max_length=50)

    @field_validator("source")
    @classmethod
    def _non_blank_source(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("source must not be blank")
        return s


class QuoteOut(QuoteIn):
    id: int
    clean_price: float
    created_at: datetime


class RepoChangeOut(BaseModel):
    announced: date = Field(description="Date the Monetary Policy Committee announced the decision")
    repo_rate_percent: float
    change_bp: int | None = Field(description="Size of the move in basis points (+25 = hike); null for the first row")
    source: str = Field(description="Report the figure was checked against")


class RepoRateOut(BaseModel):
    on: date | None = Field(description="The date asked about, or null for the latest decision")
    repo_rate_percent: float
    prime_rate_percent: float = Field(description="Prime lending rate, by convention repo + 3.5 points")
    decision: RepoChangeOut = Field(description="The decision that set this rate")
    data_as_of: date = Field(description="Date the table was last checked; later decisions are not included")


class RepoHistoryOut(BaseModel):
    data_as_of: date
    note: str
    changes: list[RepoChangeOut]
