"""コレクターの共通インターフェース。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from typing import Any


class CollectorError(RuntimeError):
    """収集に失敗した（設定不足・API エラーなど）。"""


@dataclass(frozen=True)
class SearchRequest:
    """1回の調査条件。"""

    stay_dates: list[date]
    occupancy: int = 2
    los: int = 1


@dataclass
class CollectedRate:
    """正規化済みの1レコード。

    比較の土台を揃えるため、価格は必ず「1名1泊あたり税込」に直して持つ。
    施設によって1室売り/1名売りが混在するので、ここで吸収してしまう。
    """

    source: str
    competitor_code: str
    competitor_name: str
    stay_date: date
    price_per_person: float | None
    raw_price: float | None = None
    occupancy: int = 2
    los: int = 1
    plan_key: str = ""
    plan_name: str | None = None
    room_name: str | None = None
    is_available: bool = True
    meal_type: str | None = None
    currency: str = "JPY"
    payload: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.plan_key:
            self.plan_key = "|".join(
                str(x) for x in (self.room_name or "", self.plan_name or "", self.occupancy)
            )


class RateCollector(ABC):
    """調査元ひとつぶんの実装。"""

    #: 収集元の識別子（rate_snapshots.source に入る）
    name: str = "base"

    @abstractmethod
    def collect(self, request: SearchRequest) -> list[CollectedRate]:
        """条件に合う販売価格を取得して正規化して返す。"""

    def available(self) -> tuple[bool, str]:
        """使える状態か（APIキー未設定などを事前に弾く）。"""

        return True, ""


def normalize_per_person(
    total_price: float, occupancy: int, los: int, per_person: bool = False
) -> float:
    """合計金額を「1名1泊あたり」に直す。"""

    occupancy = max(occupancy, 1)
    los = max(los, 1)
    if per_person:
        return round(total_price / los, 0)
    return round(total_price / occupancy / los, 0)
