"""時刻の扱いを1か所に閉じ込める。

宿は「今日の日付」で在庫を数える商売なので、サーバが UTC で動いていると
日本時間の 0 時〜9 時のあいだ、丸一日ぶんずれた日付でバッチが回ってしまう。
業務上の日付は必ず施設のタイムゾーンで決める。

一方、DB に残す記録時刻は UTC 固定（tz なし）に揃える。
画面側はこれを UTC として解釈して現地時刻に直している。
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from .config import get_settings


def tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def today() -> date:
    """施設のタイムゾーンでの「今日」。"""

    return datetime.now(tz()).date()


def now_local() -> datetime:
    """施設のタイムゾーンでの現在時刻（tz 付き）。"""

    return datetime.now(tz())


def now_utc() -> datetime:
    """DB に入れる記録時刻（UTC・tz なし）。"""

    return datetime.now(UTC).replace(tzinfo=None)
