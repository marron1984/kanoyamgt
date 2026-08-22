"""楽天トラベル API のレスポンス解釈のテスト（ネットワークには出ない）。"""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from kanoyamgt.collectors.base import SearchRequest
from kanoyamgt.collectors.rakuten import RakutenCollector


def _payload(charge_flag: int, total: int) -> dict:
    return {
        "hotels": [
            [
                {"hotelBasicInfo": {"hotelNo": 198805, "hotelName": "テスト宿"}},
                {
                    "roomInfo": [
                        {
                            "roomBasicInfo": {
                                "roomName": "テスト客室",
                                "planName": "テストプラン",
                                "withDinnerFlag": 1,
                                "withBreakfastFlag": 1,
                            }
                        },
                        {
                            "dailyCharge": {
                                "stayDate": "2026-09-12",
                                "total": total,
                                "chargeFlag": charge_flag,
                            }
                        },
                    ]
                },
            ]
        ]
    }


def _collector(payload: dict, status: int = 200, monkeypatch=None) -> RakutenCollector:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return RakutenCollector(client=client)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr("kanoyamgt.collectors.rakuten.time.sleep", lambda *_: None)


@pytest.fixture(autouse=True)
def _app_id(monkeypatch):
    monkeypatch.setenv("KANOYA_RAKUTEN_APPLICATION_ID", "dummy")
    from kanoyamgt import config

    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()


def test_per_room_total_is_divided_by_occupancy():
    collector = _collector(_payload(charge_flag=1, total=120_000))
    rates = collector._parse(
        _payload(1, 120_000), date(2026, 9, 12), SearchRequest(stay_dates=[], occupancy=2)
    )
    assert rates[0].price_per_person == 60_000


def test_per_person_total_is_used_as_is():
    collector = _collector(_payload(charge_flag=0, total=60_000))
    rates = collector._parse(
        _payload(0, 60_000), date(2026, 9, 12), SearchRequest(stay_dates=[], occupancy=2)
    )
    assert rates[0].price_per_person == 60_000
    assert rates[0].meal_type == "夕朝食付"


def test_404_is_treated_as_sold_out_not_an_error():
    """楽天は空室ゼロを 404 で返す。例外にせず「取れなかった日」として流す。"""

    collector = _collector({}, status=404)
    payload = collector._request_vacant(
        date(2026, 9, 12), SearchRequest(stay_dates=[], occupancy=2), {"hotelNo": "198805"}
    )
    assert payload == {}


def test_server_error_raises_collector_error():
    from kanoyamgt.collectors.base import CollectorError

    collector = _collector({"error": "boom"}, status=500)
    with pytest.raises(CollectorError):
        collector._request_vacant(
            date(2026, 9, 12), SearchRequest(stay_dates=[], occupancy=2), {"hotelNo": "1"}
        )


def test_missing_application_id_is_reported_before_calling_the_api(monkeypatch):
    monkeypatch.setenv("KANOYA_RAKUTEN_APPLICATION_ID", "")
    from kanoyamgt import config

    config.get_settings.cache_clear()
    ok, reason = RakutenCollector().available()
    assert not ok and "APPLICATION_ID" in reason
