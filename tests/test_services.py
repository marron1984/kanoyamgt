"""収集 → 集計 → 推奨 → 承認 → 反映 の一連の流れ。"""

from __future__ import annotations

import statistics
from datetime import date, timedelta

import pytest

from kanoyamgt.models import Inventory, MarketDaily, PriceRecommendation, PublishLog, RateSnapshot
from kanoyamgt.services import ingest, recommend
from kanoyamgt.services import inventory as inventory_svc
from kanoyamgt.services import publish as publish_svc


def test_collect_saves_snapshots_and_market_summary(session, today, stay_dates):
    summary = ingest.collect_rates(session, as_of=today, horizon_days=14, collector_names=["sample"])

    assert summary["saved"] > 0
    assert summary["errors"] == []
    assert session.query(RateSnapshot).count() == summary["saved"]
    assert session.query(MarketDaily).count() == 15


def test_running_collection_twice_on_the_same_day_does_not_duplicate(session, today):
    ingest.collect_rates(session, as_of=today, horizon_days=5, collector_names=["sample"])
    first = session.query(RateSnapshot).count()
    ingest.collect_rates(session, as_of=today, horizon_days=5, collector_names=["sample"])
    assert session.query(RateSnapshot).count() == first


def test_market_index_is_centred_on_one_across_the_window(session, today):
    ingest.collect_rates(session, as_of=today, horizon_days=60, collector_names=["sample"])
    indexes = [
        row.market_index
        for row in session.query(MarketDaily).all()
        if row.market_index is not None
    ]
    assert len(indexes) > 30
    assert statistics.median(indexes) == pytest.approx(1.0, abs=0.01)


def test_unknown_collector_is_reported_without_killing_the_run(session, today):
    summary = ingest.collect_rates(
        session, as_of=today, horizon_days=3, collector_names=["sample", "nonexistent"]
    )
    assert summary["saved"] > 0
    assert any("nonexistent" in e for e in summary["errors"])


def test_generate_creates_one_recommendation_per_room_per_night(session, today):
    from kanoyamgt.config import get_property

    ingest.collect_rates(session, as_of=today, horizon_days=6, collector_names=["sample"])
    summary = recommend.generate(session, as_of=today, horizon_days=6)

    expected = 7 * get_property().total_rooms
    assert session.query(PriceRecommendation).count() == expected
    assert summary["days"] == 7


def test_sold_out_nights_are_skipped(session, today):
    stay_dates = ingest.date_range(today, 3)
    inventory_svc.ensure_inventory(session, stay_dates)
    for row in session.query(Inventory).all():
        row.units_sold = row.units_total
    session.flush()

    recommend.generate(session, as_of=today, horizon_days=3)
    assert {r.status for r in session.query(PriceRecommendation).all()} == {"skipped"}


def test_latest_recommendations_returns_only_the_newest_per_room_night(session, today):
    recommend.generate(session, as_of=today, horizon_days=2)
    recommend.generate(session, as_of=today, horizon_days=2)

    rows = recommend.latest_recommendations(session, today, today + timedelta(days=2))
    assert len(rows) == len({(r.stay_date, r.room_code) for r in rows})
    assert session.query(PriceRecommendation).count() == len(rows) * 2


def test_approve_then_publish_records_the_decision_and_updates_current_rate(session, today):
    recommend.generate(session, as_of=today, horizon_days=3)
    rows = [
        r
        for r in recommend.latest_recommendations(session, today, today + timedelta(days=3))
        if r.status == "pending"
    ]
    assert rows, "承認できる提案が1件も無い"

    target = rows[0]
    recommend.decide(session, target.id, "approve", actor="テスト")
    assert target.status == "approved"

    result = publish_svc.publish(
        session,
        date_from=today,
        date_to=today + timedelta(days=3),
        connector_name="dryrun",
    )
    assert result["published"] == 1
    assert result["errors"] == 0

    log = session.query(PublishLog).one()
    assert log.price == target.recommended_price
    assert target.status == "published"

    inv = (
        session.query(Inventory)
        .filter(Inventory.stay_date == target.stay_date, Inventory.room_code == target.room_code)
        .one()
    )
    assert inv.current_rate == target.recommended_price


def test_override_replaces_the_price_and_recomputes_the_delta(session, today):
    recommend.generate(session, as_of=today, horizon_days=2)
    target = next(
        r
        for r in recommend.latest_recommendations(session, today, today + timedelta(days=2))
        if r.status != "skipped"
    )

    updated = recommend.decide(session, target.id, "override", final_price=99_000, note="女将判断")
    assert updated.recommended_price == 99_000
    assert updated.status == "approved"
    assert updated.decisions[-1].note == "女将判断"


def test_bulk_approve_only_takes_small_moves_when_a_limit_is_given(session, today):
    ingest.collect_rates(session, as_of=today, horizon_days=20, collector_names=["sample"])
    recommend.generate(session, as_of=today, horizon_days=20)

    count = recommend.approve_bulk(session, today, today + timedelta(days=20), max_change=0.03)
    approved = [
        r
        for r in recommend.latest_recommendations(session, today, today + timedelta(days=20))
        if r.status == "approved"
    ]
    assert len(approved) == count
    assert all(abs(r.delta_pct or 0) <= 0.03 for r in approved)


def test_publish_without_approvals_is_a_no_op(session, today):
    recommend.generate(session, as_of=today, horizon_days=2)
    result = publish_svc.publish(
        session, date_from=today, date_to=today + timedelta(days=2), connector_name="dryrun"
    )
    assert result["published"] == 0
    assert "承認済み" in result["message"]


def test_rejected_recommendations_are_not_published(session, today):
    recommend.generate(session, as_of=today, horizon_days=2)
    target = next(
        r
        for r in recommend.latest_recommendations(session, today, today + timedelta(days=2))
        if r.status == "pending"
    )
    recommend.decide(session, target.id, "reject")

    result = publish_svc.publish(
        session, date_from=today, date_to=today + timedelta(days=2), connector_name="dryrun"
    )
    assert result["published"] == 0


def test_csv_connector_writes_a_file(session, today, tmp_path):
    from kanoyamgt.connectors.base import RateUpdate
    from kanoyamgt.connectors.csv_export import CsvExportConnector

    connector = CsvExportConnector(out_dir=tmp_path)
    results = connector.push_rates(
        [
            RateUpdate(
                stay_date=today, room_code="R101", room_name="客室A", price=68_000
            )
        ]
    )
    assert results[0].status == "ok"
    written = list(tmp_path.glob("rates_*.csv"))
    assert len(written) == 1
    assert "68000" in written[0].read_text(encoding="utf-8-sig")


def test_previous_published_price_caps_the_next_move(session, today):
    """反映済みの価格が、次回提案の変動幅の基準になること。"""

    stay_dates = ingest.date_range(today, 1)
    inventory_svc.ensure_inventory(session, stay_dates)
    session.add(
        PublishLog(
            stay_date=today,
            room_code="R101",
            price=45_000,
            connector="dryrun",
            status="ok",
        )
    )
    session.flush()

    recommend.generate(session, as_of=today, horizon_days=1)
    row = (
        session.query(PriceRecommendation)
        .filter(PriceRecommendation.stay_date == today, PriceRecommendation.room_code == "R101")
        .one()
    )
    # 上げ幅上限 15% / 下げ幅上限 10%
    assert 45_000 * 0.90 <= row.recommended_price <= 45_000 * 1.15 + 1_000


def test_publish_keeps_the_generated_csv_in_the_database(session, today, tmp_path, monkeypatch):
    """ホスティング上でディスクが消えても、送った CSV を取り直せること。"""

    from datetime import timedelta

    from kanoyamgt.models import ExportFile

    monkeypatch.setattr("kanoyamgt.connectors.csv_export.EXPORT_DIR", tmp_path)

    recommend.generate(session, as_of=today, horizon_days=3)
    target = next(
        r
        for r in recommend.latest_recommendations(session, today, today + timedelta(days=3))
        if r.status == "pending"
    )
    recommend.decide(session, target.id, "approve")

    result = publish_svc.publish(
        session,
        date_from=today,
        date_to=today + timedelta(days=3),
        connector_name="csv",
    )
    assert result["export_id"] is not None

    export = session.get(ExportFile, result["export_id"])
    assert export.row_count == result["published"]
    assert str(int(target.recommended_price)) in export.content
    assert export.filename.startswith("rates_")


def test_dryrun_publish_produces_no_export_file(session, today):
    from datetime import timedelta

    recommend.generate(session, as_of=today, horizon_days=2)
    target = next(
        r
        for r in recommend.latest_recommendations(session, today, today + timedelta(days=2))
        if r.status == "pending"
    )
    recommend.decide(session, target.id, "approve")

    result = publish_svc.publish(
        session, date_from=today, date_to=today + timedelta(days=2), connector_name="dryrun"
    )
    assert result["export_id"] is None


def test_collection_is_chunked_so_a_timeout_still_leaves_usable_data(session, today, monkeypatch):
    """サーバレスの実行時間上限で切られても、途中までは確定した状態で残ること。"""

    from kanoyamgt.services import ingest as ingest_module

    # 2区切り目に入る前に予算を使い切った状態を作る
    monkeypatch.setattr(ingest_module, "CHUNK_DAYS", 7)
    summary = ingest.collect_rates(
        session,
        as_of=today,
        horizon_days=60,
        collector_names=["sample"],
        budget_seconds=-1,  # 最初の区切りだけ実行される
    )

    assert summary["truncated"] is True
    assert summary["saved"] > 0
    assert summary["collected_through"] == (today + timedelta(days=6)).isoformat()

    stay_dates = {r.stay_date for r in session.query(RateSnapshot).all()}
    assert min(stay_dates) == today
    assert max(stay_dates) == today + timedelta(days=6)


def test_a_partial_recollection_does_not_wipe_the_days_it_skipped(session, today):
    """部分更新しても、収集しなかった日のレートを巻き添えで消さないこと。"""

    ingest.collect_rates(session, as_of=today, horizon_days=20, collector_names=["sample"])
    before = session.query(RateSnapshot).count()
    assert before > 0

    ingest.collect_rates(
        session,
        as_of=today,
        horizon_days=6,
        date_from=today,
        collector_names=["sample"],
    )
    after = session.query(RateSnapshot).count()
    assert after == before  # 入れ替えは対象範囲だけ

    far = today + timedelta(days=18)
    assert session.query(RateSnapshot).filter(RateSnapshot.stay_date == far).count() > 0


def test_collection_can_resume_from_where_it_stopped(session, today):
    first = ingest.collect_rates(
        session, as_of=today, horizon_days=30, collector_names=["sample"], budget_seconds=-1
    )
    assert first["truncated"] is True

    resume_from = date.fromisoformat(first["collected_through"]) + timedelta(days=1)
    second = ingest.collect_rates(
        session,
        as_of=today,
        horizon_days=23,
        date_from=resume_from,
        collector_names=["sample"],
    )
    assert second["truncated"] is False

    stay_dates = {r.stay_date for r in session.query(RateSnapshot).all()}
    assert max(stay_dates) == today + timedelta(days=30)
    assert len(stay_dates) == 31  # 抜けが無い
