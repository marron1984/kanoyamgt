"""レート収集コレクター群。

新しい調査元を足すときは `RateCollector` を実装して `REGISTRY` に登録するだけ。
"""

from __future__ import annotations

from .base import CollectedRate, CollectorError, RateCollector, SearchRequest
from .manual import ManualCsvCollector
from .rakuten import RakutenCollector
from .sample import SampleCollector

REGISTRY: dict[str, type[RateCollector]] = {
    "rakuten": RakutenCollector,
    "manual": ManualCsvCollector,
    "sample": SampleCollector,
}


def build_collector(name: str) -> RateCollector:
    try:
        cls = REGISTRY[name]
    except KeyError as exc:  # pragma: no cover - 設定ミス時のみ
        raise CollectorError(
            f"未知のコレクターです: {name} (利用可能: {', '.join(REGISTRY)})"
        ) from exc
    return cls()


__all__ = [
    "REGISTRY",
    "CollectedRate",
    "CollectorError",
    "RateCollector",
    "SearchRequest",
    "build_collector",
]
