"""サイトコントローラー連携の共通インターフェース。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from typing import Any


class ConnectorError(RuntimeError):
    """反映に失敗した。"""


@dataclass
class RateUpdate:
    """1件ぶんの価格反映指示。"""

    stay_date: date
    room_code: str
    room_name: str
    price: float
    plan_code: str = ""
    plan_name: str = ""
    currency: str = "JPY"
    recommendation_id: int | None = None
    # 在庫も同時に動かす場合（クローズ/オープン）
    close_out: bool | None = None
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class PushResult:
    update: RateUpdate
    status: str          # ok / error / dryrun
    message: str = ""


@dataclass
class InventorySnapshot:
    """サイトコントローラー側から取り込む在庫（将来の双方向連携用）。"""

    stay_date: date
    room_code: str
    units_total: int
    units_sold: int
    current_rate: float | None = None
    closed: bool = False


class SiteControllerConnector(ABC):
    """価格をどこへどう送るかを抽象化する。

    この層より上（推奨エンジン・承認フロー）は、送り先が
    CSV でも API でも同じコードで動く。
    """

    name: str = "base"
    #: 双方向連携（在庫の取り込み）に対応しているか
    supports_pull: bool = False

    def health_check(self) -> tuple[bool, str]:
        """接続できる状態か。"""

        return True, ""

    @abstractmethod
    def push_rates(self, updates: list[RateUpdate]) -> list[PushResult]:
        """価格を反映する。"""

    def pull_inventory(self, stay_dates: list[date]) -> list[InventorySnapshot]:
        """在庫と現行価格を取り込む（未対応なら例外）。"""

        raise NotImplementedError(f"{self.name} は在庫の取り込みに未対応です")
