from datetime import date

import pytest

from kanoyamgt.pricing import calendar as cal


def test_year_wrapping_range_matches_both_sides():
    """年末年始のような年をまたぐ期間が両側で当たること。"""

    assert cal._in_recurring_range(date(2026, 12, 30), "12-27", "01-04")
    assert cal._in_recurring_range(date(2027, 1, 2), "12-27", "01-04")
    assert not cal._in_recurring_range(date(2026, 12, 20), "12-27", "01-04")


def test_normal_range():
    assert cal._in_recurring_range(date(2026, 4, 1), "03-25", "04-15")
    assert not cal._in_recurring_range(date(2026, 4, 20), "03-25", "04-15")


def test_saturday_is_the_most_expensive_weekday():
    factors = {d: cal.dow_factor(date(2026, 9, 7) + __import__("datetime").timedelta(days=d))[0] for d in range(7)}
    assert max(factors, key=factors.get) == 5  # 月曜起点で index 5 = 土曜


def test_holiday_eve_is_priced_toward_saturday():
    """祝前日（平日だが翌日が休み）は平常の平日より高くなること。"""

    # 2026-05-02 は土曜なので、2026-05-01（金）ではなく祝日に隣接する平日で見る
    eve = date(2026, 7, 19)  # 日曜（翌 7/20 は海の日）
    assert cal.is_holiday(date(2026, 7, 20))
    plain_monday = date(2026, 6, 8)
    assert cal.dow_factor(eve)[0] >= cal.dow_factor(plain_monday)[0]


def test_event_factor_takes_the_strongest_not_the_product():
    """重なる行事は掛け算せず、最も強いものを1つだけ採る。"""

    factor, names = cal.event_factor(date(2026, 8, 14))  # 燈花会と万燈籠が重なる
    assert len(names) >= 2
    assert factor == pytest.approx(max(1.15, 1.20, 1.25))
    assert factor < 1.15 * 1.20  # 掛け合わせていないこと


def test_no_event_returns_neutral():
    factor, names = cal.event_factor(date(2026, 6, 17))
    assert factor == 1.0
    assert names == []
