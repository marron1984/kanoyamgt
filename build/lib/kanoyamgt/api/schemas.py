"""API のリクエスト / レスポンス定義。"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field


class RoomOut(BaseModel):
    code: str
    name: str
    capacity: int
    base_rate: float
    floor_rate: float
    ceiling_rate: float


class PropertyOut(BaseModel):
    code: str
    name: str
    address: str
    rate_basis: str
    default_occupancy: int
    meal_plan: str
    rooms: list[RoomOut]


class FactorOut(BaseModel):
    key: str
    label: str
    value: float
    detail: str = ""


class RecommendationOut(BaseModel):
    id: int
    stay_date: date
    room_code: str
    room_name: str = ""
    base_rate: float
    recommended_price: float
    current_price: float | None = None
    delta_pct: float | None = None
    floor_rate: float
    ceiling_rate: float
    status: str
    explanation: str
    occupancy_rate: float | None = None
    market_median: float | None = None
    factors: list[FactorOut] = Field(default_factory=list)
    computed_at: datetime


class MarketOut(BaseModel):
    stay_date: date
    collected_on: date
    samples: int
    available_samples: int
    availability_rate: float | None = None
    min_price: float | None = None
    p25_price: float | None = None
    median_price: float | None = None
    p75_price: float | None = None
    max_price: float | None = None
    market_index: float | None = None


class DayOut(BaseModel):
    stay_date: date
    weekday: str
    is_holiday: bool
    events: list[str] = Field(default_factory=list)
    season: str = ""
    units_total: int = 0
    units_sold: int = 0
    occupancy_rate: float = 0.0
    market: MarketOut | None = None
    recommendations: list[RecommendationOut] = Field(default_factory=list)


class CalendarOut(BaseModel):
    date_from: date
    date_to: date
    property_name: str
    days: list[DayOut]


class SummaryOut(BaseModel):
    property_name: str
    total_rooms: int
    horizon_days: int
    pending: int
    total: int
    increase: int
    decrease: int
    max_increase_pct: float
    max_decrease_pct: float
    last_collect: datetime | None = None
    last_publish: datetime | None = None
    connector: str
    auto_publish: bool


class DecisionIn(BaseModel):
    action: str = Field(description="approve / reject / override")
    final_price: float | None = None
    note: str | None = None
    actor: str = "operator"


class BulkApproveIn(BaseModel):
    date_from: date
    date_to: date
    max_change: float | None = None
    actor: str = "operator"


class JobIn(BaseModel):
    days: int | None = None
    connector: str | None = None
    #: この宿泊日から収集する（部分更新用）。省略時は今日から。
    date_from: date | None = None


class CompetitorOut(BaseModel):
    code: str
    name: str
    tier: str
    weight: float
    rakuten_hotel_no: str | None = None
    note: str | None = None
