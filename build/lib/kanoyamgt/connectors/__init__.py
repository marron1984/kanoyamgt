"""サイトコントローラー等への反映アダプタ。

当面は CSV 出力（人が管理画面にアップロード）で運用し、
API 接続の契約が取れ次第 `GenericHttpConnector` を実装して差し替える。
`SiteControllerConnector` から先を触らずに済むよう、境界をここに固めてある。
"""

from __future__ import annotations

from .base import ConnectorError, PushResult, RateUpdate, SiteControllerConnector
from .csv_export import CsvExportConnector
from .dryrun import DryRunConnector
from .generic_http import GenericHttpConnector

REGISTRY: dict[str, type[SiteControllerConnector]] = {
    "csv": CsvExportConnector,
    "dryrun": DryRunConnector,
    "http": GenericHttpConnector,
}


def build_connector(name: str) -> SiteControllerConnector:
    try:
        cls = REGISTRY[name]
    except KeyError as exc:  # pragma: no cover
        raise ConnectorError(
            f"未知のコネクタです: {name} (利用可能: {', '.join(REGISTRY)})"
        ) from exc
    return cls()


__all__ = [
    "REGISTRY",
    "ConnectorError",
    "PushResult",
    "RateUpdate",
    "SiteControllerConnector",
    "build_connector",
]
