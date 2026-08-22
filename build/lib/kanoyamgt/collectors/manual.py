"""手入力 CSV からの取り込み。

API に載っていない販路（一休・Relux・公式サイト直販など）の価格は、
どうしても人が見て入力する運用が残る。その受け皿。

data/manual_rates.csv の想定フォーマット:

    stay_date,competitor_code,competitor_name,price,basis,occupancy,plan_name,room_name,available
    2026-09-12,fufu_nara,ふふ奈良,88000,per_person,2,基本プラン,スイート,1
    2026-09-12,ikyu_xxx,一休限定,120000,per_room,2,,,1

  basis: per_person（1名あたり）/ per_room（1室あたり）
  available: 1=空きあり / 0=満室
"""

from __future__ import annotations

import csv
import logging
from pathlib import Path

from ..config import DATA_DIR
from .base import CollectedRate, RateCollector, SearchRequest, normalize_per_person

logger = logging.getLogger(__name__)

DEFAULT_CSV = DATA_DIR / "manual_rates.csv"


class ManualCsvCollector(RateCollector):
    name = "manual"

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or DEFAULT_CSV

    def available(self) -> tuple[bool, str]:
        if not self.path.exists():
            return False, f"手入力CSVがありません: {self.path}"
        return True, ""

    def collect(self, request: SearchRequest) -> list[CollectedRate]:
        ok, reason = self.available()
        if not ok:
            logger.info("manual コレクターをスキップ: %s", reason)
            return []

        wanted = set(request.stay_dates)
        out: list[CollectedRate] = []

        with self.path.open(encoding="utf-8-sig", newline="") as fh:
            for row_no, row in enumerate(csv.DictReader(fh), start=2):
                try:
                    rate = self._parse_row(row, wanted, request)
                except (ValueError, KeyError) as exc:
                    logger.warning("%s の %d 行目を読み飛ばしました: %s", self.path, row_no, exc)
                    continue
                if rate is not None:
                    out.append(rate)

        return out

    @staticmethod
    def _parse_row(row: dict[str, str], wanted: set, request: SearchRequest) -> CollectedRate | None:
        from datetime import date as _date

        stay_date = _date.fromisoformat(row["stay_date"].strip())
        if wanted and stay_date not in wanted:
            return None

        occupancy = int(row.get("occupancy") or request.occupancy)
        available = str(row.get("available", "1")).strip() not in ("0", "false", "False", "")
        raw_price = float(row["price"]) if row.get("price") else None
        per_person = None
        if raw_price is not None:
            per_person = normalize_per_person(
                raw_price,
                occupancy,
                request.los,
                per_person=(row.get("basis", "per_person").strip() == "per_person"),
            )

        return CollectedRate(
            source="manual",
            competitor_code=row["competitor_code"].strip(),
            competitor_name=(row.get("competitor_name") or row["competitor_code"]).strip(),
            stay_date=stay_date,
            price_per_person=per_person,
            raw_price=raw_price,
            occupancy=occupancy,
            los=request.los,
            plan_name=(row.get("plan_name") or "").strip() or None,
            room_name=(row.get("room_name") or "").strip() or None,
            is_available=available,
        )
