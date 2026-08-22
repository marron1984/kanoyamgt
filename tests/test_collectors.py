from datetime import date

from kanoyamgt.collectors import SearchRequest, build_collector
from kanoyamgt.collectors.base import normalize_per_person
from kanoyamgt.collectors.manual import ManualCsvCollector


def test_normalize_per_room_price_to_per_person():
    assert normalize_per_person(120_000, occupancy=2, los=1) == 60_000
    assert normalize_per_person(120_000, occupancy=2, los=2) == 30_000


def test_normalize_leaves_per_person_price_alone():
    assert normalize_per_person(60_000, occupancy=2, los=1, per_person=True) == 60_000


def test_sample_collector_is_deterministic():
    request = SearchRequest(stay_dates=[date(2026, 11, 21)])
    first = build_collector("sample").collect(request)
    second = build_collector("sample").collect(request)
    assert [r.price_per_person for r in first] == [r.price_per_person for r in second]


def test_sample_collector_covers_every_configured_competitor():
    from kanoyamgt.config import get_competitors

    rates = build_collector("sample").collect(SearchRequest(stay_dates=[date(2026, 11, 21)]))
    assert {r.competitor_code for r in rates} == {c.code for c in get_competitors()}


def test_sold_out_rows_have_no_price(tmp_path):
    rates = build_collector("sample").collect(
        SearchRequest(stay_dates=[date(2026, 11, 21) ])
    )
    for rate in rates:
        assert rate.is_available == (rate.price_per_person is not None)


def test_manual_csv_normalizes_both_price_bases(tmp_path):
    csv_path = tmp_path / "manual.csv"
    csv_path.write_text(
        "stay_date,competitor_code,competitor_name,price,basis,occupancy,plan_name,room_name,available\n"
        "2026-09-12,a,施設A,88000,per_person,2,プラン,客室,1\n"
        "2026-09-12,b,施設B,120000,per_room,2,プラン,客室,1\n"
        "2026-09-12,c,施設C,,per_room,2,,,0\n",
        encoding="utf-8",
    )
    rates = ManualCsvCollector(csv_path).collect(SearchRequest(stay_dates=[date(2026, 9, 12)]))
    by_code = {r.competitor_code: r for r in rates}
    assert by_code["a"].price_per_person == 88_000
    assert by_code["b"].price_per_person == 60_000
    assert by_code["c"].is_available is False


def test_manual_csv_skips_broken_rows_instead_of_failing(tmp_path):
    csv_path = tmp_path / "manual.csv"
    csv_path.write_text(
        "stay_date,competitor_code,price,basis,occupancy\n"
        "not-a-date,a,88000,per_person,2\n"
        "2026-09-12,b,88000,per_person,2\n",
        encoding="utf-8",
    )
    rates = ManualCsvCollector(csv_path).collect(SearchRequest(stay_dates=[date(2026, 9, 12)]))
    assert [r.competitor_code for r in rates] == ["b"]


def test_manual_csv_reports_missing_file_instead_of_raising(tmp_path):
    collector = ManualCsvCollector(tmp_path / "missing.csv")
    ok, reason = collector.available()
    assert not ok and "手入力CSV" in reason
    assert collector.collect(SearchRequest(stay_dates=[date(2026, 9, 12)])) == []
