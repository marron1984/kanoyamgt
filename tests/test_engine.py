from datetime import date

from kanoyamgt.config import RoomConfig, get_property
from kanoyamgt.pricing import PricingEngine, PricingInput

ROOM = RoomConfig(
    code="TEST", name="テスト客室", capacity=2,
    base_rate=50_000, floor_rate=40_000, ceiling_rate=100_000,
)


def make(**kwargs) -> PricingInput:
    defaults = {
        "stay_date": date(2026, 6, 17),   # 平常期の水曜
        "as_of": date(2026, 6, 1),
        "room": ROOM,
        "house_units_total": 5,
        "house_units_sold": 2,
        "current_price": 50_000,
    }
    defaults.update(kwargs)
    return PricingInput(**defaults)


def test_ordinary_midweek_stays_near_the_base_rate():
    result = PricingEngine().compute(make())
    assert 40_000 <= result.recommended_price <= 60_000
    assert result.status in ("pending", "no_change")


def test_high_season_saturday_is_priced_above_a_plain_wednesday():
    plain = PricingEngine().compute(make())
    peak = PricingEngine().compute(make(stay_date=date(2026, 11, 21), as_of=date(2026, 8, 1)))
    assert peak.recommended_price > plain.recommended_price


def test_price_never_breaks_the_floor_even_when_everything_is_bad():
    result = PricingEngine().compute(
        make(
            stay_date=date(2026, 1, 20),
            as_of=date(2026, 1, 20),
            house_units_sold=0,
            market_index=0.5,
            market_samples=9,
            previous_price=40_000,
        )
    )
    assert result.recommended_price >= ROOM.floor_rate


def test_price_never_breaks_the_ceiling_even_when_everything_is_good():
    result = PricingEngine().compute(
        make(
            stay_date=date(2026, 12, 31),
            as_of=date(2026, 1, 1),
            house_units_sold=4,
            market_index=2.0,
            market_samples=9,
            previous_price=100_000,
        )
    )
    assert result.recommended_price <= ROOM.ceiling_rate


def test_sold_out_rooms_are_skipped():
    result = PricingEngine().compute(make(units_total=1, units_sold=1))
    assert result.status == "skipped"
    assert "満室" in result.explanation


def test_closed_rooms_are_skipped():
    assert PricingEngine().compute(make(closed=True)).status == "skipped"


def test_tiny_changes_are_reported_as_no_change():
    result = PricingEngine().compute(make())
    tuned = PricingEngine().compute(make(current_price=result.recommended_price))
    assert tuned.status == "no_change"


def test_every_factor_is_recorded_for_audit():
    result = PricingEngine().compute(make())
    keys = {f.key for f in result.factors}
    assert keys == {"dow", "season", "event", "lead_time", "pace", "market", "scarcity"}
    assert all(f.detail for f in result.factors)


def test_explanation_names_the_biggest_driver():
    result = PricingEngine().compute(
        make(stay_date=date(2026, 4, 29), as_of=date(2026, 3, 1))  # GW
    )
    assert "ゴールデンウィーク" in result.explanation


def test_recommendation_is_reproducible():
    a = PricingEngine().compute(make())
    b = PricingEngine().compute(make())
    assert a.recommended_price == b.recommended_price


def test_real_property_rooms_all_price_within_their_own_bounds():
    engine = PricingEngine()
    for room in get_property().rooms:
        result = engine.compute(make(room=room, current_price=room.base_rate))
        assert room.floor_rate <= result.recommended_price <= room.ceiling_rate
