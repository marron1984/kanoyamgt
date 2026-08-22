import pytest

from kanoyamgt.pricing import rules


def test_expected_occupancy_is_interpolated_between_curve_points():
    at_90 = rules.expected_occupancy(90)
    at_60 = rules.expected_occupancy(60)
    at_75 = rules.expected_occupancy(75)
    assert at_60 > at_75 > at_90  # 直前ほど埋まっている
    assert at_75 == pytest.approx((at_60 + at_90) / 2, abs=0.01)


def test_expected_occupancy_clamps_outside_the_curve():
    assert rules.expected_occupancy(9999) == rules.expected_occupancy(180)
    assert rules.expected_occupancy(0) == rules.expected_occupancy(-5)


def test_pace_factor_rewards_being_ahead_and_discounts_being_behind():
    ahead, _ = rules.pace_factor(30, 0.95)
    on_track, _ = rules.pace_factor(30, rules.expected_occupancy(30))
    behind, _ = rules.pace_factor(30, 0.10)
    assert ahead > on_track > behind
    assert on_track == pytest.approx(1.0)


def test_last_minute_deepens_the_discount_when_behind():
    normal, _ = rules.pace_factor(30, 0.10)
    last_minute, _ = rules.pace_factor(2, 0.10)
    assert last_minute < normal


def test_market_factor_is_neutral_without_enough_samples():
    factor, detail = rules.market_factor(1.5, samples=1)
    assert factor == 1.0
    assert "サンプル不足" in detail


def test_market_factor_applies_only_part_of_the_gap():
    """弾性 0.5 なら、市場が +20% でも自社は +10% しか動かない。"""

    factor, _ = rules.market_factor(1.20, samples=8)
    assert factor == pytest.approx(1.10, abs=0.001)


def test_market_factor_is_clipped():
    high, _ = rules.market_factor(5.0, samples=8)
    low, _ = rules.market_factor(0.1, samples=8)
    assert high <= 1.20
    assert low >= 0.90


def test_low_competitor_availability_pushes_price_up():
    tight, _ = rules.market_factor(1.0, samples=8, availability_rate=0.05)
    loose, _ = rules.market_factor(1.0, samples=8, availability_rate=0.95)
    assert tight > loose


def test_scarcity_factor_increases_as_rooms_run_out():
    assert rules.scarcity_factor(1)[0] > rules.scarcity_factor(2)[0] >= rules.scarcity_factor(4)[0]


def test_guardrails_clip_to_floor_and_ceiling():
    price, notes = rules.apply_guardrails(1_000_000, 40_000, 100_000, None)
    assert price == 100_000
    assert any("上限" in n for n in notes)

    price, notes = rules.apply_guardrails(1_000, 40_000, 100_000, None)
    assert price == 40_000
    assert any("下限" in n for n in notes)


def test_guardrails_limit_the_daily_move():
    # 前回 50,000 円 / 上げ幅上限 15% なので 57,500 → 丸めて 58,000 円
    price, notes = rules.apply_guardrails(90_000, 30_000, 200_000, previous_price=50_000)
    assert price == 58_000
    assert any("上げ幅上限" in n for n in notes)


def test_rounding_uses_the_configured_unit():
    assert rules.round_price(54_400) == 54_000
    assert rules.round_price(54_600) == 55_000


def test_rounding_is_half_up_not_bankers():
    """54,500 円が 54,000 円に落ちない（Python 既定の偶数丸めを使わない）。"""

    assert rules.round_price(54_500) == 55_000
    assert rules.round_price(53_500) == 54_000
