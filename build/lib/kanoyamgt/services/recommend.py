"""推奨価格の生成と、人による承認フロー。

推奨は履歴として積む（同じ宿泊日でも計算のたびに1行増える）。
「あの日いくらで出すと決めたのか、誰がいつ決めたのか」を後から追えることを優先している。
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..clock import now_utc, today
from ..config import get_property, get_settings
from ..models import JobRun, MarketDaily, PriceDecision, PriceRecommendation, PublishLog
from ..pricing import PricingEngine, PricingInput
from .ingest import date_range
from .inventory import ensure_inventory, house_occupancy, load_inventory

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = ("pending", "approved", "published", "no_change")


def generate(
    session: Session,
    as_of: date | None = None,
    horizon_days: int | None = None,
) -> dict:
    """対象期間ぶんの推奨価格を計算して保存する。"""

    settings = get_settings()
    prop = get_property()
    as_of = as_of or today()
    horizon_days = horizon_days if horizon_days is not None else settings.horizon_days
    stay_dates = date_range(as_of, horizon_days)

    job = JobRun(job="generate_recommendations", started_at=now_utc())
    session.add(job)
    session.flush()

    ensure_inventory(session, stay_dates)
    inventory = load_inventory(session, stay_dates)
    market = latest_market(session, stay_dates)
    previous = _previous_prices(session, stay_dates)

    engine = PricingEngine()
    counts = {"pending": 0, "no_change": 0, "skipped": 0}

    for stay_date in stay_dates:
        day_rows = [inventory[(stay_date, r.code)] for r in prop.rooms if (stay_date, r.code) in inventory]
        total, sold = house_occupancy(day_rows)
        market_row = market.get(stay_date)

        for room in prop.rooms:
            inv = inventory.get((stay_date, room.code))
            if inv is None:
                continue

            data = PricingInput(
                stay_date=stay_date,
                as_of=as_of,
                room=room,
                units_total=inv.units_total,
                units_sold=inv.units_sold,
                house_units_total=total or prop.total_rooms,
                house_units_sold=sold,
                market_index=market_row.market_index if market_row else None,
                market_median=market_row.median_price if market_row else None,
                market_samples=market_row.available_samples if market_row else 0,
                market_availability_rate=market_row.availability_rate if market_row else None,
                current_price=inv.current_rate,
                previous_price=previous.get((stay_date, room.code)) or inv.current_rate,
                closed=inv.closed,
            )
            result = engine.compute(data)

            session.add(
                PriceRecommendation(
                    stay_date=stay_date,
                    room_code=room.code,
                    computed_at=now_utc(),
                    base_rate=result.base_rate,
                    raw_price=result.raw_price,
                    recommended_price=result.recommended_price,
                    current_price=result.current_price,
                    delta_pct=result.delta_pct,
                    floor_rate=result.floor_rate,
                    ceiling_rate=result.ceiling_rate,
                    factors=result.factors_dict(),
                    explanation=result.explanation,
                    status=result.status,
                    occupancy_rate=result.occupancy_rate,
                    market_median=result.market_median,
                )
            )
            counts[result.status] = counts.get(result.status, 0) + 1

    session.flush()
    summary = {
        "as_of": as_of.isoformat(),
        "days": len(stay_dates),
        "rooms": prop.total_rooms,
        **counts,
    }
    job.finished_at = now_utc()
    job.status = "ok"
    job.detail = summary
    session.flush()
    return summary


# ----------------------------------------------------------------------
def latest_market(session: Session, stay_dates: list[date]) -> dict[date, MarketDaily]:
    """宿泊日ごとに、最も新しい調査日の市場サマリを取る。"""

    latest = (
        select(
            MarketDaily.stay_date.label("stay_date"),
            func.max(MarketDaily.collected_on).label("collected_on"),
        )
        .where(MarketDaily.stay_date.in_(stay_dates))
        .group_by(MarketDaily.stay_date)
        .subquery()
    )
    rows = session.scalars(
        select(MarketDaily).join(
            latest,
            (MarketDaily.stay_date == latest.c.stay_date)
            & (MarketDaily.collected_on == latest.c.collected_on),
        )
    ).all()
    return {row.stay_date: row for row in rows}


def _previous_prices(session: Session, stay_dates: list[date]) -> dict[tuple[date, str], float]:
    """直近で実際に反映した価格（変動幅ガードレールの基準）。"""

    rows = session.scalars(
        select(PublishLog)
        .where(PublishLog.stay_date.in_(stay_dates), PublishLog.status.in_(("ok", "dryrun")))
        .order_by(PublishLog.published_at)
    ).all()
    return {(row.stay_date, row.room_code): row.price for row in rows}


def latest_recommendations(
    session: Session,
    date_from: date,
    date_to: date,
    room_code: str | None = None,
) -> list[PriceRecommendation]:
    """宿泊日 × 客室ごとに最新の1件だけを返す。"""

    latest = (
        select(
            PriceRecommendation.stay_date.label("stay_date"),
            PriceRecommendation.room_code.label("room_code"),
            func.max(PriceRecommendation.id).label("id"),
        )
        .where(PriceRecommendation.stay_date.between(date_from, date_to))
        .group_by(PriceRecommendation.stay_date, PriceRecommendation.room_code)
        .subquery()
    )
    stmt = (
        select(PriceRecommendation)
        .join(latest, PriceRecommendation.id == latest.c.id)
        .order_by(PriceRecommendation.stay_date, PriceRecommendation.room_code)
    )
    if room_code:
        stmt = stmt.where(PriceRecommendation.room_code == room_code)
    return list(session.scalars(stmt).all())


def decide(
    session: Session,
    recommendation_id: int,
    action: str,
    actor: str = "operator",
    final_price: float | None = None,
    note: str | None = None,
) -> PriceRecommendation:
    """承認 / 却下 / 手動上書き。"""

    if action not in ("approve", "reject", "override"):
        raise ValueError(f"未知の操作です: {action}")

    reco = session.get(PriceRecommendation, recommendation_id)
    if reco is None:
        raise LookupError(f"推奨価格が見つかりません: id={recommendation_id}")

    if action == "override":
        if final_price is None:
            raise ValueError("override には final_price が必要です")
        reco.recommended_price = float(final_price)
        if reco.current_price:
            reco.delta_pct = (reco.recommended_price - reco.current_price) / reco.current_price
        reco.status = "approved"
    elif action == "approve":
        reco.status = "approved"
    else:
        reco.status = "rejected"

    session.add(
        PriceDecision(
            recommendation_id=reco.id,
            actor=actor,
            action=action,
            final_price=final_price if final_price is not None else reco.recommended_price,
            note=note,
        )
    )
    session.flush()
    return reco


def approve_bulk(
    session: Session,
    date_from: date,
    date_to: date,
    actor: str = "operator",
    max_change: float | None = None,
) -> int:
    """期間内の pending をまとめて承認する。

    max_change を指定すると、変動幅がそれ以下の「小さな提案」だけを承認する。
    大きく動かす提案は必ず個別に目視してもらう運用を想定している。
    """

    rows = [
        r
        for r in latest_recommendations(session, date_from, date_to)
        if r.status == "pending"
        and (max_change is None or abs(r.delta_pct or 0.0) <= max_change)
    ]
    for row in rows:
        decide(session, row.id, "approve", actor=actor, note="一括承認")
    return len(rows)


def pending_summary(session: Session, as_of: date | None = None, horizon_days: int = 60) -> dict:
    as_of = as_of or today()
    rows = latest_recommendations(session, as_of, as_of + timedelta(days=horizon_days))
    pending = [r for r in rows if r.status == "pending"]
    ups = [r for r in pending if (r.delta_pct or 0) > 0]
    downs = [r for r in pending if (r.delta_pct or 0) < 0]
    return {
        "total": len(rows),
        "pending": len(pending),
        "increase": len(ups),
        "decrease": len(downs),
        "max_increase_pct": max((r.delta_pct or 0) for r in ups) if ups else 0.0,
        "max_decrease_pct": min((r.delta_pct or 0) for r in downs) if downs else 0.0,
    }
