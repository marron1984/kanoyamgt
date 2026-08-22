"""業務日付がタイムゾーンで決まること。

UTC のサーバに載せたときに、日本時間の未明で日付が1日ずれると
「今日の在庫」を取り違える。ここは落とせない。
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest

from kanoyamgt import clock, config


@pytest.fixture()
def jst(monkeypatch):
    monkeypatch.setenv("KANOYA_TIMEZONE", "Asia/Tokyo")
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()


def test_business_date_uses_the_property_timezone_not_utc(jst):
    # UTC では 8/21、日本時間ではすでに 8/22
    utc_moment = datetime(2026, 8, 21, 20, 30, tzinfo=UTC)
    with patch("kanoyamgt.clock.datetime") as fake:
        fake.now.side_effect = lambda tz=None: utc_moment.astimezone(tz) if tz else utc_moment
        assert clock.today().isoformat() == "2026-08-22"


def test_recorded_timestamps_are_naive_utc(jst):
    stamp = clock.now_utc()
    assert stamp.tzinfo is None
    assert abs((stamp - datetime.now(UTC).replace(tzinfo=None)).total_seconds()) < 5


def test_local_now_carries_the_offset(jst):
    assert clock.now_local().utcoffset().total_seconds() == 9 * 3600
