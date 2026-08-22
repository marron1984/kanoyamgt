"""推奨価格エンジン。

    推奨 = 基準料金 × 曜日 × シーズン × イベント × リードタイム
                  × ペース × マーケット × 希少性
         → 下限/上限/変動制限 → 丸め

なぜ「掛け算 + ガードレール」かというと、
理由が1つずつ分解できて、運用側が納得したうえで係数を触れるから。
機械学習で1つの数字を出すより、まずここを信頼できる形にするのを優先している。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from ..config import RoomConfig, get_pricing_config
from . import calendar as cal
from . import rules


@dataclass
class PricingInput:
    stay_date: date
    as_of: date
    room: RoomConfig
    units_total: int = 1
    units_sold: int = 0
    house_units_total: int = 1
    house_units_sold: int = 0
    market_index: float | None = None
    market_median: float | None = None
    market_samples: int = 0
    market_availability_rate: float | None = None
    current_price: float | None = None
    previous_price: float | None = None
    closed: bool = False

    @property
    def days_out(self) -> int:
        return (self.stay_date - self.as_of).days

    @property
    def house_occupancy(self) -> float:
        if self.house_units_total <= 0:
            return 0.0
        return self.house_units_sold / self.house_units_total

    @property
    def rooms_left(self) -> int:
        return max(self.house_units_total - self.house_units_sold, 0)


@dataclass
class Factor:
    key: str
    label: str
    value: float
    detail: str = ""

    def as_dict(self) -> dict:
        return {"key": self.key, "label": self.label, "value": self.value, "detail": self.detail}


@dataclass
class PricingResult:
    stay_date: date
    room_code: str
    base_rate: float
    raw_price: float
    recommended_price: float
    floor_rate: float
    ceiling_rate: float
    current_price: float | None
    delta_pct: float | None
    status: str
    factors: list[Factor] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    explanation: str = ""
    occupancy_rate: float | None = None
    market_median: float | None = None

    def factors_dict(self) -> dict:
        return {f.key: f.as_dict() for f in self.factors}


class PricingEngine:
    """設定を読み込んで推奨価格を計算する。"""

    def __init__(self) -> None:
        self.cfg = get_pricing_config()

    def compute(self, data: PricingInput) -> PricingResult:
        room = data.room
        guard = self.cfg.get("guardrails", {})

        factors = self._factors(data)
        multiplier = 1.0
        for f in factors:
            multiplier *= f.value

        raw_price = room.base_rate * multiplier
        price, notes = rules.apply_guardrails(
            raw_price, room.floor_rate, room.ceiling_rate, data.previous_price
        )

        delta_pct = None
        if data.current_price:
            delta_pct = (price - data.current_price) / data.current_price

        status = self._status(data, delta_pct, guard)
        result = PricingResult(
            stay_date=data.stay_date,
            room_code=room.code,
            base_rate=room.base_rate,
            raw_price=round(raw_price, 0),
            recommended_price=price,
            floor_rate=room.floor_rate,
            ceiling_rate=room.ceiling_rate,
            current_price=data.current_price,
            delta_pct=delta_pct,
            status=status,
            factors=factors,
            notes=notes,
            occupancy_rate=data.house_occupancy,
            market_median=data.market_median,
        )
        result.explanation = build_explanation(data, result)
        return result

    # ------------------------------------------------------------------
    def _factors(self, data: PricingInput) -> list[Factor]:
        dow_value, dow_label = cal.dow_factor(data.stay_date)
        season_value, season_label = cal.season_factor(data.stay_date)
        event_value, event_names = cal.event_factor(data.stay_date)
        lead_value, lead_label = rules.lead_time_factor(max(data.days_out, 0))
        pace_value, pace_label = rules.pace_factor(max(data.days_out, 0), data.house_occupancy)
        market_value, market_label = rules.market_factor(
            data.market_index, data.market_samples, data.market_availability_rate
        )
        scarcity_value, scarcity_label = rules.scarcity_factor(data.rooms_left)

        return [
            Factor("dow", "曜日", dow_value, dow_label),
            Factor("season", "シーズン", season_value, season_label),
            Factor("event", "イベント", event_value, "、".join(event_names) or "なし"),
            Factor("lead_time", "リードタイム", lead_value, lead_label),
            Factor("pace", "販売ペース", pace_value, pace_label),
            Factor("market", "競合相場", market_value, market_label),
            Factor("scarcity", "在庫希少性", scarcity_value, scarcity_label),
        ]

    @staticmethod
    def _status(data: PricingInput, delta_pct: float | None, guard: dict) -> str:
        if data.closed:
            return "skipped"
        if guard.get("skip_when_sold_out", True) and data.units_sold >= data.units_total:
            return "skipped"
        threshold = float(guard.get("min_change_threshold", 0.0))
        if delta_pct is not None and abs(delta_pct) < threshold:
            return "no_change"
        return "pending"


def build_explanation(data: PricingInput, result: PricingResult) -> str:
    """なぜこの価格になったかを日本語1段落で残す。

    承認画面で「何を根拠に上げた/下げたのか」が分からないと運用が回らないので、
    計算のたびに必ず書き出して DB に持たせる。
    """

    if result.status == "skipped":
        return f"{data.stay_date:%m/%d} {data.room.name}: 満室または販売停止のため価格提案を行いません。"

    moves = [f for f in result.factors if abs(f.value - 1.0) >= 0.005]
    moves.sort(key=lambda f: abs(f.value - 1.0), reverse=True)
    reasons = [f"{f.label}{(f.value - 1) * 100:+.0f}%（{f.detail}）" for f in moves[:4]]

    head = (
        f"{data.stay_date:%Y/%m/%d} {data.room.name}｜基準 {result.base_rate:,.0f}円 → "
        f"推奨 {result.recommended_price:,.0f}円"
    )
    if result.current_price:
        head += f"（現在 {result.current_price:,.0f}円 / {result.delta_pct:+.1%}）"

    body = "主因: " + "、".join(reasons) if reasons else "主因: 基準どおり（特筆すべき変動要因なし）"
    tail = "。".join(result.notes)
    market = ""
    if result.market_median:
        market = f" 競合中央値 {result.market_median:,.0f}円。"

    return f"{head}。{body}。{market}{tail}".strip()
