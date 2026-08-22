"""承認済み価格の反映。

安全側の既定:
  * 反映されるのは「承認済み」だけ
  * KANOYA_AUTO_PUBLISH=true のときのみ、変動幅の小さい提案を自動承認する
    （大きく動かす提案は必ず人が見る）
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import now_utc, today
from ..config import get_pricing_config, get_property, get_settings
from ..connectors import RateUpdate, build_connector
from ..models import ExportFile, Inventory, JobRun, PriceRecommendation, PublishLog
from .recommend import decide, latest_recommendations

logger = logging.getLogger(__name__)


def publish(
    session: Session,
    date_from: date | None = None,
    date_to: date | None = None,
    connector_name: str | None = None,
    actor: str = "system",
    auto_approve: bool | None = None,
) -> dict:
    settings = get_settings()
    prop = get_property()
    guard = get_pricing_config().get("guardrails", {})

    date_from = date_from or today()
    date_to = date_to or (date_from + timedelta(days=settings.horizon_days))
    connector_name = connector_name or settings.connector
    auto_approve = settings.auto_publish if auto_approve is None else auto_approve

    job = JobRun(job="publish", started_at=now_utc())
    session.add(job)
    session.flush()

    rows = latest_recommendations(session, date_from, date_to)

    if auto_approve:
        limit = float(guard.get("auto_publish_max_change", 0.05))
        for row in rows:
            if row.status == "pending" and abs(row.delta_pct or 0.0) <= limit:
                decide(
                    session,
                    row.id,
                    "approve",
                    actor="auto",
                    note=f"自動承認（変動 {abs(row.delta_pct or 0):.1%} ≦ {limit:.0%}）",
                )

    approved = [r for r in rows if r.status == "approved"]
    if not approved:
        summary = {
            "connector": connector_name,
            "published": 0,
            "errors": 0,
            "message": "承認済みの推奨価格がありません",
        }
        job.finished_at = now_utc()
        job.status = "ok"
        job.detail = summary
        session.flush()
        return summary

    updates = [
        RateUpdate(
            stay_date=r.stay_date,
            room_code=r.room_code,
            room_name=prop.room(r.room_code).name,
            price=r.recommended_price,
            recommendation_id=r.id,
        )
        for r in approved
    ]

    connector = build_connector(connector_name)
    ok, reason = connector.health_check()
    if not ok:
        summary = {"connector": connector_name, "published": 0, "errors": len(updates), "message": reason}
        job.finished_at = now_utc()
        job.status = "error"
        job.detail = summary
        session.flush()
        raise RuntimeError(f"コネクタ {connector_name} が利用できません: {reason}")

    results = connector.push_rates(updates)
    by_id = {r.id: r for r in approved}

    published = errors = 0
    for result in results:
        update = result.update
        session.add(
            PublishLog(
                stay_date=update.stay_date,
                room_code=update.room_code,
                price=update.price,
                connector=connector_name,
                status=result.status,
                message=result.message,
                recommendation_id=update.recommendation_id,
            )
        )
        reco: PriceRecommendation | None = by_id.get(update.recommendation_id or -1)
        if result.status in ("ok", "dryrun"):
            published += 1
            if reco is not None:
                reco.status = "published"
            _apply_current_rate(session, update.stay_date, update.room_code, update.price)
        else:
            errors += 1

    export_id = _store_export(session, connector, connector_name, published)

    session.flush()
    summary = {
        "connector": connector_name,
        "published": published,
        "errors": errors,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "actor": actor,
        "export_id": export_id,
    }
    job.finished_at = now_utc()
    job.status = "error" if errors else "ok"
    job.detail = summary
    session.flush()
    return summary


def _store_export(session: Session, connector, connector_name: str, rows: int) -> int | None:
    """コネクタが CSV を作ったなら、その中身を DB に残す。

    ホスティング上のディスクは再起動で消えるので、
    「先週アップロードしたのと同じ CSV をもう一度出す」がファイルではできない。
    """

    content = getattr(connector, "last_content", None)
    if not content:
        return None

    export = ExportFile(
        filename=getattr(connector, "last_filename", "rates.csv"),
        connector=connector_name,
        row_count=rows,
        content=content,
    )
    session.add(export)
    session.flush()
    return export.id


def _apply_current_rate(session: Session, stay_date: date, room_code: str, price: float) -> None:
    """反映した価格を自社の「現在価格」として持ち直す。

    次回の推奨計算は、この値との差分を提案として出す。
    """

    row = session.scalar(
        select(Inventory).where(
            Inventory.stay_date == stay_date, Inventory.room_code == room_code
        )
    )
    if row is None:
        row = Inventory(stay_date=stay_date, room_code=room_code, units_total=1)
        session.add(row)
    row.current_rate = price
    row.updated_at = now_utc()
