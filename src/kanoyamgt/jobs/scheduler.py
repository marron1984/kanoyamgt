"""日次バッチのスケジューラ。

cron が使える環境なら `kanoya daily` を crontab に置くだけで足りる。
常駐プロセスで完結させたい場合（Windows サーバや PaaS）にこちらを使う。

    python -m kanoyamgt.jobs.scheduler

既定のスケジュール（Asia/Tokyo）:
    05:30  競合レート収集 → 推奨価格の再計算
    09:00  変動幅の小さい提案を自動反映（KANOYA_AUTO_PUBLISH=true のときのみ）

朝いちに推奨を出しておき、出社後に人が確認して承認する、という運用を想定している。
"""

from __future__ import annotations

import logging
import signal
import sys

from apscheduler.schedulers.base import BaseScheduler
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from ..config import get_settings
from ..db import init_db, session_scope
from ..services import ingest, recommend
from ..services import publish as publish_svc

logger = logging.getLogger(__name__)


def morning_batch() -> None:
    """収集 → 推奨。失敗しても次の日の実行は止めない。"""

    try:
        with session_scope() as session:
            collected = ingest.collect_rates(session)
            computed = recommend.generate(session)
        logger.info("朝バッチ完了: 収集%s件 / 提案%s件", collected["saved"], computed.get("pending"))
    except Exception:
        logger.exception("朝バッチが失敗しました")


def publish_batch() -> None:
    """自動反映（有効時のみ）。"""

    settings = get_settings()
    if not settings.auto_publish:
        logger.info("KANOYA_AUTO_PUBLISH=false のため自動反映はスキップします")
        return
    try:
        with session_scope() as session:
            result = publish_svc.publish(session, actor="scheduler")
        logger.info("反映完了: %s件 / エラー%s件", result["published"], result["errors"])
    except Exception:
        logger.exception("自動反映が失敗しました")


def configure(scheduler: BaseScheduler) -> BaseScheduler:
    """ジョブを登録する。

    常駐プロセス（`python -m kanoyamgt.jobs.scheduler`）でも、
    Web アプリに相乗りする BackgroundScheduler でも同じ設定を使えるように分けてある。
    """

    scheduler.add_job(
        morning_batch,
        CronTrigger(hour=5, minute=30),
        id="morning_batch",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    scheduler.add_job(
        publish_batch,
        CronTrigger(hour=9, minute=0),
        id="publish_batch",
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    return scheduler


def build_scheduler() -> BlockingScheduler:
    return configure(BlockingScheduler(timezone=get_settings().timezone))


def main() -> None:  # pragma: no cover
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    init_db()
    scheduler = build_scheduler()

    def _shutdown(*_args: object) -> None:
        logger.info("スケジューラを停止します")
        scheduler.shutdown(wait=False)
        sys.exit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    logger.info("スケジューラを開始しました（%s）", get_settings().timezone)
    scheduler.start()


if __name__ == "__main__":  # pragma: no cover
    main()
