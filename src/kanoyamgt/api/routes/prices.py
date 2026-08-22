"""価格まわりの JSON API。"""

from __future__ import annotations

import io
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...clock import today as business_today
from ...config import get_competitors, get_property, get_settings
from ...db import get_session
from ...models import ExportFile, Inventory, JobRun, MarketDaily, PriceRecommendation
from ...pricing import calendar as cal
from ...services import ingest, recommend
from ...services import publish as publish_svc
from ..schemas import (
    BulkApproveIn,
    CalendarOut,
    CompetitorOut,
    DayOut,
    DecisionIn,
    JobIn,
    MarketOut,
    PropertyOut,
    RecommendationOut,
    SummaryOut,
)

router = APIRouter(prefix="/api", tags=["prices"])

_WEEKDAY_JA = ["月", "火", "水", "木", "金", "土", "日"]


def _room_name(code: str) -> str:
    try:
        return get_property().room(code).name
    except KeyError:
        return code


def _to_reco_out(row: PriceRecommendation) -> RecommendationOut:
    factors = list((row.factors or {}).values())
    return RecommendationOut(
        id=row.id,
        stay_date=row.stay_date,
        room_code=row.room_code,
        room_name=_room_name(row.room_code),
        base_rate=row.base_rate,
        recommended_price=row.recommended_price,
        current_price=row.current_price,
        delta_pct=row.delta_pct,
        floor_rate=row.floor_rate,
        ceiling_rate=row.ceiling_rate,
        status=row.status,
        explanation=row.explanation,
        occupancy_rate=row.occupancy_rate,
        market_median=row.market_median,
        factors=factors,
        computed_at=row.computed_at,
    )


def _to_market_out(row: MarketDaily) -> MarketOut:
    return MarketOut.model_validate(row, from_attributes=True)


# ----------------------------------------------------------------------
@router.get("/property", response_model=PropertyOut)
def property_info() -> PropertyOut:
    prop = get_property()
    return PropertyOut(
        code=prop.code,
        name=prop.name,
        address=prop.address,
        rate_basis=prop.rate_basis,
        default_occupancy=prop.default_occupancy,
        meal_plan=prop.meal_plan,
        rooms=[r.__dict__ for r in prop.rooms],  # type: ignore[arg-type]
    )


@router.get("/competitors", response_model=list[CompetitorOut])
def competitors() -> list[CompetitorOut]:
    return [CompetitorOut(**c.__dict__) for c in get_competitors()]


@router.get("/summary", response_model=SummaryOut)
def summary(days: int = Query(60, ge=1, le=400), session: Session = Depends(get_session)) -> SummaryOut:
    settings = get_settings()
    prop = get_property()
    stats = recommend.pending_summary(session, horizon_days=days)

    last_collect = session.scalar(
        select(func.max(JobRun.finished_at)).where(JobRun.job == "collect_rates")
    )
    last_publish = session.scalar(
        select(func.max(JobRun.finished_at)).where(JobRun.job == "publish")
    )

    return SummaryOut(
        property_name=prop.name,
        total_rooms=prop.total_rooms,
        horizon_days=days,
        last_collect=last_collect,
        last_publish=last_publish,
        connector=settings.connector,
        auto_publish=settings.auto_publish,
        **stats,
    )


@router.get("/calendar", response_model=CalendarOut)
def calendar_view(
    date_from: date | None = Query(None, alias="from"),
    date_to: date | None = Query(None, alias="to"),
    days: int = Query(30, ge=1, le=200),
    session: Session = Depends(get_session),
) -> CalendarOut:
    prop = get_property()
    date_from = date_from or business_today()
    date_to = date_to or (date_from + timedelta(days=days - 1))
    if date_to < date_from:
        raise HTTPException(status_code=400, detail="to は from 以降の日付にしてください")

    stay_dates = [date_from + timedelta(days=i) for i in range((date_to - date_from).days + 1)]

    recos = recommend.latest_recommendations(session, date_from, date_to)
    by_date: dict[date, list[PriceRecommendation]] = {}
    for row in recos:
        by_date.setdefault(row.stay_date, []).append(row)

    inv_rows = session.scalars(
        select(Inventory).where(Inventory.stay_date.between(date_from, date_to))
    ).all()
    inv_by_date: dict[date, list[Inventory]] = {}
    for row in inv_rows:
        inv_by_date.setdefault(row.stay_date, []).append(row)

    market = recommend.latest_market(session, stay_dates)

    days_out: list[DayOut] = []
    for stay_date in stay_dates:
        inv = inv_by_date.get(stay_date, [])
        total = sum(i.units_total for i in inv if not i.closed) or prop.total_rooms
        sold = sum(i.units_sold for i in inv if not i.closed)
        _, season = cal.season_factor(stay_date)
        _, events = cal.event_factor(stay_date)
        market_row = market.get(stay_date)

        days_out.append(
            DayOut(
                stay_date=stay_date,
                weekday=_WEEKDAY_JA[stay_date.weekday()],
                is_holiday=cal.is_holiday(stay_date),
                events=events,
                season=season,
                units_total=total,
                units_sold=sold,
                occupancy_rate=(sold / total) if total else 0.0,
                market=_to_market_out(market_row) if market_row else None,
                recommendations=[_to_reco_out(r) for r in sorted(by_date.get(stay_date, []), key=lambda x: x.room_code)],
            )
        )

    return CalendarOut(
        date_from=date_from, date_to=date_to, property_name=prop.name, days=days_out
    )


@router.get("/recommendations", response_model=list[RecommendationOut])
def recommendations(
    date_from: date | None = Query(None, alias="from"),
    date_to: date | None = Query(None, alias="to"),
    days: int = Query(30, ge=1, le=400),
    status: str | None = None,
    room: str | None = None,
    session: Session = Depends(get_session),
) -> list[RecommendationOut]:
    date_from = date_from or business_today()
    date_to = date_to or (date_from + timedelta(days=days - 1))
    rows = recommend.latest_recommendations(session, date_from, date_to, room)
    if status:
        rows = [r for r in rows if r.status == status]
    return [_to_reco_out(r) for r in rows]


@router.get("/recommendations/{reco_id}", response_model=RecommendationOut)
def recommendation_detail(reco_id: int, session: Session = Depends(get_session)) -> RecommendationOut:
    row = session.get(PriceRecommendation, reco_id)
    if row is None:
        raise HTTPException(status_code=404, detail="推奨価格が見つかりません")
    return _to_reco_out(row)


@router.post("/recommendations/{reco_id}/decision", response_model=RecommendationOut)
def decide(
    reco_id: int, body: DecisionIn, session: Session = Depends(get_session)
) -> RecommendationOut:
    try:
        row = recommend.decide(
            session,
            reco_id,
            body.action,
            actor=body.actor,
            final_price=body.final_price,
            note=body.note,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _to_reco_out(row)


@router.post("/approve-bulk")
def approve_bulk(body: BulkApproveIn, session: Session = Depends(get_session)) -> dict:
    count = recommend.approve_bulk(
        session, body.date_from, body.date_to, actor=body.actor, max_change=body.max_change
    )
    return {"approved": count}


@router.get("/market", response_model=list[MarketOut])
def market(
    date_from: date | None = Query(None, alias="from"),
    date_to: date | None = Query(None, alias="to"),
    days: int = Query(60, ge=1, le=400),
    session: Session = Depends(get_session),
) -> list[MarketOut]:
    date_from = date_from or business_today()
    date_to = date_to or (date_from + timedelta(days=days - 1))
    stay_dates = [date_from + timedelta(days=i) for i in range((date_to - date_from).days + 1)]
    rows = recommend.latest_market(session, stay_dates)
    return [_to_market_out(rows[d]) for d in sorted(rows)]


# ---- ジョブ ----------------------------------------------------------
@router.post("/jobs/collect")
def job_collect(body: JobIn | None = None, session: Session = Depends(get_session)) -> dict:
    """競合レートを収集する。

    サーバレスでは1リクエストの実行時間に上限があるため、
    KANOYA_REQUEST_BUDGET_SECONDS を目安に切りのいいところで打ち切る。
    打ち切られた場合は `truncated` が true で返り、
    `collected_through` の翌日から続きを叩けばよい。
    """

    return ingest.collect_rates(
        session,
        horizon_days=(body.days if body else None),
        date_from=(body.date_from if body else None),
    )


@router.post("/jobs/recommend")
def job_recommend(body: JobIn | None = None, session: Session = Depends(get_session)) -> dict:
    return recommend.generate(session, horizon_days=(body.days if body else None))


@router.post("/jobs/publish")
def job_publish(body: JobIn | None = None, session: Session = Depends(get_session)) -> dict:
    days = body.days if body else None
    today = business_today()
    horizon = days if days is not None else get_settings().horizon_days
    try:
        return publish_svc.publish(
            session,
            date_from=today,
            date_to=today + timedelta(days=horizon),
            connector_name=body.connector if body else None,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/exports")
def list_exports(limit: int = Query(20, ge=1, le=100), session: Session = Depends(get_session)) -> list[dict]:
    """過去に生成した反映用CSVの一覧。"""

    rows = session.scalars(
        select(ExportFile).order_by(ExportFile.id.desc()).limit(limit)
    ).all()
    return [
        {
            "id": r.id,
            "filename": r.filename,
            "connector": r.connector,
            "row_count": r.row_count,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]


@router.get("/exports/{export_id}")
def download_export(export_id: int, session: Session = Depends(get_session)) -> StreamingResponse:
    """反映用CSVを取り出す。

    ホスティング上ではディスクが消えるため、DB に残した中身から復元する。
    """

    row = session.get(ExportFile, export_id)
    if row is None:
        raise HTTPException(status_code=404, detail="CSVが見つかりません")
    return StreamingResponse(
        iter([row.content.encode("utf-8-sig")]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{row.filename}"'},
    )


@router.get("/export.csv")
def export_csv(
    date_from: date | None = Query(None, alias="from"),
    date_to: date | None = Query(None, alias="to"),
    days: int = Query(60, ge=1, le=400),
    status: str | None = None,
    session: Session = Depends(get_session),
) -> StreamingResponse:
    """推奨価格を CSV で落とす（会議資料やサイトコントローラー手動投入用）。"""

    import csv

    date_from = date_from or business_today()
    date_to = date_to or (date_from + timedelta(days=days - 1))
    rows = recommend.latest_recommendations(session, date_from, date_to)
    if status:
        rows = [r for r in rows if r.status == status]

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["宿泊日", "曜日", "客室コード", "客室名", "現在価格", "推奨価格", "差分", "状態", "競合中央値", "根拠"]
    )
    for r in rows:
        writer.writerow(
            [
                r.stay_date.isoformat(),
                _WEEKDAY_JA[r.stay_date.weekday()],
                r.room_code,
                _room_name(r.room_code),
                int(r.current_price) if r.current_price else "",
                int(r.recommended_price),
                f"{r.delta_pct:+.1%}" if r.delta_pct is not None else "",
                r.status,
                int(r.market_median) if r.market_median else "",
                r.explanation,
            ]
        )

    buffer.seek(0)
    filename = f"kanoya_prices_{date_from:%Y%m%d}_{date_to:%Y%m%d}.csv"
    return StreamingResponse(
        iter([buffer.getvalue().encode("utf-8-sig")]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
