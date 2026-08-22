"""各係数の計算とガードレール。

ここは「数値をどう解釈するか」だけを持ち、DB もネットワークも触らない。
そのぶん単体テストで挙動を固定しやすい。
"""

from __future__ import annotations

import math
from itertools import pairwise

from ..config import get_pricing_config


def lead_time_factor(days_out: int) -> tuple[float, str]:
    for band in get_pricing_config().get("lead_time", []):
        if int(band["min_days"]) <= days_out <= int(band["max_days"]):
            return float(band["factor"]), f"残{days_out}日"
    return 1.0, f"残{days_out}日"


def expected_occupancy(days_out: int) -> float:
    """標準ブッキングカーブ上の、その残日数における想定稼働率。

    カーブは離散点で定義されているので、間は線形補間する。
    """

    curve = sorted(
        (
            (int(p["days_out"]), float(p["expected_occupancy"]))
            for p in get_pricing_config().get("pace", {}).get("curve", [])
        ),
        key=lambda x: x[0],
    )
    if not curve:
        return 0.0
    days_out = max(days_out, 0)
    if days_out <= curve[0][0]:
        return curve[0][1]
    if days_out >= curve[-1][0]:
        return curve[-1][1]

    for (d1, o1), (d2, o2) in pairwise(curve):
        if d1 <= days_out <= d2:
            if d2 == d1:
                return o2
            ratio = (days_out - d1) / (d2 - d1)
            return o1 + (o2 - o1) * ratio
    return curve[-1][1]


def pace_factor(days_out: int, occupancy_rate: float) -> tuple[float, str]:
    """想定カーブに対する実績のズレを価格係数に変える。"""

    cfg = get_pricing_config().get("pace", {})
    expected = expected_occupancy(days_out)
    gap = occupancy_rate - expected

    factor = 1.0
    for band in sorted(
        cfg.get("gap_factors", []), key=lambda b: float(b["min_gap"]), reverse=True
    ):
        if gap >= float(band["min_gap"]):
            factor = float(band["factor"])
            break

    # 直前かつ遅行しているときは下げ幅を少し強める（当日在庫を残さない）
    last_minute_days = int(cfg.get("last_minute_days", 5))
    if days_out <= last_minute_days and gap < 0 and factor < 1.0:
        factor -= float(cfg.get("last_minute_discount_boost", 0.0))

    label = f"実績{occupancy_rate:.0%} / 想定{expected:.0%} (差{gap:+.0%})"
    return round(factor, 4), label


def market_factor(
    market_index: float | None, samples: int, availability_rate: float | None = None
) -> tuple[float, str]:
    """競合の「価格」と「売れ行き」を、弾性を掛けて自社に部分的に反映する。

    競合に丸ごと追随すると値崩れの連鎖に巻き込まれるので、
    乖離の一部（elasticity）だけを取り込み、上下にクリップする。

    market_index は暦要因を除いた残差（services/ingest.py で算出）なので、
    曜日・シーズン係数との二重計上にはならない。
    """

    cfg = get_pricing_config().get("market", {})
    min_samples = int(cfg.get("min_samples", 3))
    if market_index is None or samples < min_samples:
        return 1.0, f"競合サンプル不足({samples}件)のため市場係数は未適用"

    elasticity = float(cfg.get("elasticity", 0.5))
    factor = 1.0 + (market_index - 1.0) * elasticity

    detail = f"市場指数{market_index:.2f} ({samples}件)"
    if availability_rate is not None:
        pivot = float(cfg.get("availability_pivot", 0.55))
        weight = float(cfg.get("availability_weight", 0.0))
        factor *= 1.0 + (pivot - availability_rate) * weight
        detail += f" / 競合空室率{availability_rate:.0%}"

    clipped = min(max(factor, float(cfg.get("min_factor", 0.9))), float(cfg.get("max_factor", 1.2)))
    return round(clipped, 4), detail


def scarcity_factor(rooms_left: int) -> tuple[float, str]:
    for band in sorted(
        get_pricing_config().get("scarcity", []), key=lambda b: int(b["rooms_left"])
    ):
        if rooms_left <= int(band["rooms_left"]):
            return float(band["factor"]), f"残{rooms_left}室"
    return 1.0, f"残{rooms_left}室"


def round_price(price: float) -> float:
    """設定された単位に丸める。

    nearest は「五捨」ではなく素直な四捨五入にしてある。
    Python の round() は偶数丸めなので 54,500 円が 54,000 円になり、
    現場の感覚と食い違う。金額を扱う以上そこは驚きのない挙動を優先する。
    また 50,000 × 1.15 が 57,499.999… になるような浮動小数の誤差で
    丸め位置がずれないよう、割る前に一度だけ誤差を落としている。
    """

    cfg = get_pricing_config().get("guardrails", {})
    unit = int(cfg.get("rounding_unit", 1000)) or 1
    mode = str(cfg.get("rounding_mode", "nearest"))
    units = round(price, 6) / unit
    if mode == "up":
        return float(math.ceil(units) * unit)
    if mode == "down":
        return float(math.floor(units) * unit)
    return float(math.floor(units + 0.5) * unit)


def apply_guardrails(
    raw_price: float,
    floor_rate: float,
    ceiling_rate: float,
    previous_price: float | None,
) -> tuple[float, list[str]]:
    """下限・上限・1日あたりの変動制限を順に当てて、最後に丸める。"""

    cfg = get_pricing_config().get("guardrails", {})
    notes: list[str] = []
    price = raw_price

    if previous_price:
        up_cap = previous_price * (1 + float(cfg.get("max_daily_change_up", 1.0)))
        down_cap = previous_price * (1 - float(cfg.get("max_daily_change_down", 1.0)))
        if price > up_cap:
            price = up_cap
            notes.append(f"前回価格からの上げ幅上限で {up_cap:,.0f}円 に抑制")
        elif price < down_cap:
            price = down_cap
            notes.append(f"前回価格からの下げ幅上限で {down_cap:,.0f}円 に抑制")

    if ceiling_rate and price > ceiling_rate:
        price = ceiling_rate
        notes.append(f"上限価格 {ceiling_rate:,.0f}円 で頭打ち")
    if floor_rate and price < floor_rate:
        price = floor_rate
        notes.append(f"下限価格 {floor_rate:,.0f}円 で下支え")

    return round_price(price), notes
