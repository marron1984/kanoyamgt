"""自社在庫の管理。

本番では PMS / サイトコントローラーから日次で取り込む想定。
それまでは CSV 取り込みとダッシュボードからの手入力で回せるようにしておく。
"""

from __future__ import annotations

import csv
import logging
from datetime import date
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..clock import now_utc
from ..clock import today as business_today
from ..config import DATA_DIR, get_property
from ..models import Inventory

logger = logging.getLogger(__name__)

DEFAULT_INVENTORY_CSV = DATA_DIR / "inventory.csv"


def ensure_inventory(session: Session, stay_dates: list[date]) -> int:
    """対象日の在庫行が無ければ作る（全室空室・現行価格は基準料金）。"""

    prop = get_property()
    existing = {
        (row.stay_date, row.room_code)
        for row in session.scalars(
            select(Inventory).where(Inventory.stay_date.in_(stay_dates))
        ).all()
    }
    created = 0
    for stay_date in stay_dates:
        for room in prop.rooms:
            if (stay_date, room.code) in existing:
                continue
            session.add(
                Inventory(
                    stay_date=stay_date,
                    room_code=room.code,
                    units_total=1,
                    units_sold=0,
                    current_rate=room.base_rate,
                )
            )
            created += 1
    session.flush()
    return created


def load_inventory(session: Session, stay_dates: list[date]) -> dict[tuple[date, str], Inventory]:
    rows = session.scalars(
        select(Inventory).where(Inventory.stay_date.in_(stay_dates))
    ).all()
    return {(row.stay_date, row.room_code): row for row in rows}


def house_occupancy(rows: list[Inventory]) -> tuple[int, int]:
    """(総室数, 販売済室数)。販売停止の部屋は分母から外す。"""

    total = sum(r.units_total for r in rows if not r.closed)
    sold = sum(r.units_sold for r in rows if not r.closed)
    return total, sold


def import_inventory_csv(session: Session, path: Path | None = None) -> int:
    """PMS からの日次エクスポートを取り込む。

    想定フォーマット:
        stay_date,room_code,units_total,units_sold,current_rate,closed
        2026-09-12,R101,1,1,68000,0
    """

    path = path or DEFAULT_INVENTORY_CSV
    if not path.exists():
        raise FileNotFoundError(f"在庫CSVがありません: {path}")

    updated = 0
    with path.open(encoding="utf-8-sig", newline="") as fh:
        for row_no, raw in enumerate(csv.DictReader(fh), start=2):
            try:
                stay_date = date.fromisoformat(raw["stay_date"].strip())
                room_code = raw["room_code"].strip()
            except (KeyError, ValueError) as exc:
                logger.warning("%s の %d 行目を読み飛ばしました: %s", path, row_no, exc)
                continue

            row = session.scalar(
                select(Inventory).where(
                    Inventory.stay_date == stay_date, Inventory.room_code == room_code
                )
            )
            if row is None:
                row = Inventory(stay_date=stay_date, room_code=room_code)
                session.add(row)

            row.units_total = int(raw.get("units_total") or 1)
            row.units_sold = int(raw.get("units_sold") or 0)
            if raw.get("current_rate"):
                row.current_rate = float(raw["current_rate"])
            row.closed = str(raw.get("closed", "0")).strip() in ("1", "true", "True")
            row.updated_at = now_utc()
            updated += 1

    session.flush()
    return updated


def seed_demo_inventory(session: Session, stay_dates: list[date]) -> int:
    """デモ用に、それらしいブッキング状況を作る（本番では使わない）。"""

    import hashlib

    from ..pricing.rules import expected_occupancy

    ensure_inventory(session, stay_dates)
    rows = session.scalars(
        select(Inventory).where(Inventory.stay_date.in_(stay_dates))
    ).all()
    today = business_today()
    for row in rows:
        days_out = max((row.stay_date - today).days, 0)
        # 標準ブッキングカーブをやや下回る想定で置く。
        # そのままカーブどおりに埋めると全日「据置」になって画面が確認できないため、
        # 進み/遅れが混ざるくらいの水準にしてある。
        pressure = expected_occupancy(days_out) * 0.8
        if row.stay_date.weekday() in (4, 5):  # 金・土
            pressure *= 1.15
        pressure = min(max(pressure, 0.05), 0.95)
        seed = hashlib.sha256(f"{row.stay_date}{row.room_code}".encode()).digest()
        draw = int.from_bytes(seed[:4], "big") / 0xFFFFFFFF
        row.units_sold = 1 if draw < pressure else 0
        row.updated_at = now_utc()
    session.flush()
    return len(rows)
