"""ログ出力だけするコネクタ。API 接続の切り替え検証や本番前の確認に使う。"""

from __future__ import annotations

import logging

from .base import PushResult, RateUpdate, SiteControllerConnector

logger = logging.getLogger(__name__)


class DryRunConnector(SiteControllerConnector):
    name = "dryrun"

    def push_rates(self, updates: list[RateUpdate]) -> list[PushResult]:
        results = []
        for u in updates:
            logger.info(
                "[dryrun] %s %s(%s) -> %s円", u.stay_date, u.room_name, u.room_code, f"{u.price:,.0f}"
            )
            results.append(PushResult(update=u, status="dryrun", message="送信していません"))
        return results
