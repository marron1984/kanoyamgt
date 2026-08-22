"""CSV 出力コネクタ（当面の既定）。

サイトコントローラーの管理画面には、たいてい料金の一括アップロード機能がある。
API 接続の契約が済むまでは、ここで出した CSV を人が取り込む運用で回す。
出力した内容はそのまま publish_logs にも残るので、後追いできる。
"""

from __future__ import annotations

import csv
import io
import logging
from pathlib import Path

from ..clock import now_local
from ..config import EXPORT_DIR
from .base import PushResult, RateUpdate, SiteControllerConnector

logger = logging.getLogger(__name__)

HEADER = [
    "stay_date",
    "room_code",
    "room_name",
    "plan_code",
    "plan_name",
    "price",
    "currency",
    "close_out",
]


class CsvExportConnector(SiteControllerConnector):
    name = "csv"

    def __init__(self, out_dir: Path | None = None) -> None:
        self.out_dir = out_dir or EXPORT_DIR
        #: 直前に生成した CSV。呼び出し側が DB に保存して配布できるようにする
        #: （ホスティング上ではディスクが再起動で消えるため）
        self.last_filename: str | None = None
        self.last_content: str | None = None

    def push_rates(self, updates: list[RateUpdate]) -> list[PushResult]:
        if not updates:
            return []

        stamp = now_local().strftime("%Y%m%d_%H%M%S")
        filename = f"rates_{stamp}.csv"

        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(HEADER)
        for u in updates:
            writer.writerow(
                [
                    u.stay_date.isoformat(),
                    u.room_code,
                    u.room_name,
                    u.plan_code,
                    u.plan_name,
                    int(u.price),
                    u.currency,
                    "" if u.close_out is None else int(u.close_out),
                ]
            )
        self.last_filename = filename
        self.last_content = buffer.getvalue()

        # ディスクにも置いておく（VPS などディスクが残る環境向け）。
        # 書けなくても処理は続ける ― 本体は DB に保存される中身のほう。
        try:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            (self.out_dir / filename).write_text(self.last_content, encoding="utf-8-sig")
            logger.info("価格CSVを出力しました: %s (%d件)", self.out_dir / filename, len(updates))
        except OSError as exc:
            logger.warning("CSVをディスクに保存できませんでした（%s）。DBには保存されます。", exc)

        return [PushResult(update=u, status="ok", message=f"CSV出力: {filename}") for u in updates]

    def latest_export(self) -> Path | None:
        if not self.out_dir.exists():
            return None
        files = sorted(self.out_dir.glob("rates_*.csv"))
        return files[-1] if files else None
