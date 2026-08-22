"""オフライン検証用のダミーレート生成。

API キーがなくてもダッシュボードとロジックを一通り動かせるようにするためのもの。
宿泊日から決定的に値を作るので、何度実行しても同じ結果になり、
テストの期待値が揺れない。本番運用では KANOYA_COLLECTORS から外すこと。
"""

from __future__ import annotations

import hashlib
from datetime import date

from ..config import get_competitors
from .base import CollectedRate, RateCollector, SearchRequest

#: 競合ごとの価格帯の中心（1名1泊・2食付き相当の想定）
_TIER_BASE = {"direct": 62000.0, "secondary": 42000.0, "reference": 30000.0}

_DOW_FACTOR = [0.92, 0.90, 0.92, 0.95, 1.10, 1.28, 0.98]  # 月〜日
_MONTH_FACTOR = {
    1: 0.85, 2: 0.86, 3: 1.06, 4: 1.18, 5: 1.05, 6: 0.88,
    7: 0.96, 8: 1.10, 9: 1.02, 10: 1.12, 11: 1.30, 12: 0.95,
}


def _jitter(seed: str, spread: float) -> float:
    """seed から決定的に -spread〜+spread の揺らぎを作る。"""

    digest = hashlib.sha256(seed.encode()).digest()
    unit = int.from_bytes(digest[:4], "big") / 0xFFFFFFFF  # 0..1
    return 1.0 + (unit * 2 - 1) * spread


class SampleCollector(RateCollector):
    name = "sample"

    def collect(self, request: SearchRequest) -> list[CollectedRate]:
        out: list[CollectedRate] = []
        for stay_date in request.stay_dates:
            for comp in get_competitors():
                out.append(self._make(comp, stay_date, request))
        return out

    def _make(self, comp, stay_date: date, request: SearchRequest) -> CollectedRate:
        base = _TIER_BASE.get(comp.tier, 40000.0)
        price = (
            base
            * _DOW_FACTOR[stay_date.weekday()]
            * _MONTH_FACTOR[stay_date.month]
            * _jitter(f"{comp.code}:{stay_date}", 0.10)
        )
        # 3割弱くらいは満室に見せて、空室率の動きも検証できるようにする
        sold_out = _jitter(f"soldout:{comp.code}:{stay_date}", 1.0) < 0.72

        return CollectedRate(
            source=self.name,
            competitor_code=comp.code,
            competitor_name=comp.name,
            stay_date=stay_date,
            price_per_person=round(price / 1000) * 1000 if not sold_out else None,
            raw_price=round(price, 0),
            occupancy=request.occupancy,
            los=request.los,
            plan_name="サンプルプラン",
            room_name="サンプル客室",
            meal_type="夕朝食付",
            is_available=not sold_out,
        )
