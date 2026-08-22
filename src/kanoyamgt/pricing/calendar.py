"""暦（曜日・祝日・シーズン・イベント）から係数を出す。

奈良は行事の当たり外れが素直に稼働に出る土地なので、
イベントカレンダーは運用で育てる前提にしてある（config/events.yaml）。
"""

from __future__ import annotations

import functools
from datetime import date, timedelta

from ..config import get_events_config, get_pricing_config

_DOW_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_DOW_JA = ["月", "火", "水", "木", "金", "土", "日"]


@functools.lru_cache(maxsize=1)
def _holidays() -> set[date]:
    raw = get_events_config().get("holidays") or []
    return {date.fromisoformat(str(d)) for d in raw}


def is_holiday(day: date) -> bool:
    return day in _holidays()


def is_holiday_eve(day: date) -> bool:
    """翌日が休み（祝日または土日）で、当日が平日 = 実質の「土曜」。"""

    if day.weekday() >= 5:
        return False
    nxt = day + timedelta(days=1)
    return is_holiday(nxt) or nxt.weekday() >= 5


def _in_recurring_range(day: date, start: str, end: str) -> bool:
    """"MM-DD" 形式の範囲判定。年をまたぐ範囲（12-27〜01-04）にも対応。"""

    key = (day.month, day.day)
    s_month, s_day = (int(x) for x in start.split("-"))
    e_month, e_day = (int(x) for x in end.split("-"))
    start_key, end_key = (s_month, s_day), (e_month, e_day)
    if start_key <= end_key:
        return start_key <= key <= end_key
    return key >= start_key or key <= end_key


def dow_factor(day: date) -> tuple[float, str]:
    """曜日係数。祝前日は土曜寄りに、祝日当日は日曜寄りにブレンドする。"""

    cfg = get_pricing_config()
    table = cfg.get("dow", {})
    base = float(table.get(_DOW_KEYS[day.weekday()], 1.0))
    sat = float(table.get("sat", base))
    sun = float(table.get("sun", base))

    label = f"{_DOW_JA[day.weekday()]}曜"
    if is_holiday_eve(day):
        blend = float(cfg.get("holiday_eve_blend", 0.0))
        return base + (sat - base) * blend, f"{label}(祝前日)"
    if is_holiday(day) and day.weekday() < 5:
        blend = float(cfg.get("holiday_blend", 0.0))
        return base + (sun - base) * blend, f"{label}(祝日)"
    return base, label


def season_factor(day: date) -> tuple[float, str]:
    for season in get_pricing_config().get("seasons", []):
        if _in_recurring_range(day, str(season["from"]), str(season["to"])):
            return float(season["factor"]), str(season["name"])
    return 1.0, "通常期"


def event_factor(day: date) -> tuple[float, list[str]]:
    """該当イベントのうち最も強い係数を採用する（掛け合わせない）。

    「紅葉ピーク」と「正倉院展」のように重なる行事を掛け算すると
    現実離れした価格になるため、最大値を1つだけ採る方針にしている。
    """

    best = 1.0
    names: list[str] = []
    for event in get_events_config().get("events", []):
        start, end = str(event["from"]), str(event["to"])
        hit = (
            _in_recurring_range(day, start, end)
            if event.get("recurring", True)
            else date.fromisoformat(start) <= day <= date.fromisoformat(end)
        )
        if not hit:
            continue
        names.append(str(event["name"]))
        best = max(best, float(event.get("factor", 1.0)))
    return best, names


def clear_cache() -> None:
    _holidays.cache_clear()
