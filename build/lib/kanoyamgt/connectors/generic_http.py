"""サイトコントローラー HTTP API コネクタ（将来の本番接続用の骨格）。

国内のサイトコントローラー（TL-リンカーン / 手間いらず / ねっぱん! 等）は
いずれも「認証 → 日付×プラン×客室の料金・在庫を一括送信 → 結果を受け取る」
という同じ形をしている。ベンダごとに違うのは

  * 認証方式（Basic / トークン / IP 制限）
  * リクエストの器（JSON / XML / フォーム）
  * 客室・プランのID体系

の3点だけなので、その3点を config/sitecontroller.yaml と
`_build_payload()` に閉じ込めてある。接続契約が取れたら
このクラスのマッピングを埋めるだけで本番に載る。

  ⚠ 本番投入前に必ず:
     1. ベンダのサンドボックスで往復を確認する
     2. KANOYA_AUTO_PUBLISH=false のまま dryrun で差分を目視する
     3. 1日の変更上限（config/pricing.yaml の guardrails）を確認する
"""

from __future__ import annotations

import logging
import time
from datetime import date
from typing import Any

import httpx
import yaml

from ..config import CONFIG_DIR, get_settings
from .base import (
    ConnectorError,
    InventorySnapshot,
    PushResult,
    RateUpdate,
    SiteControllerConnector,
)

logger = logging.getLogger(__name__)

MAPPING_PATH = CONFIG_DIR / "sitecontroller.yaml"
MAX_RETRY = 3
BATCH_SIZE = 100


class GenericHttpConnector(SiteControllerConnector):
    name = "http"
    supports_pull = True

    def __init__(self, client: httpx.Client | None = None) -> None:
        self.settings = get_settings()
        self.mapping = self._load_mapping()
        self._client = client or httpx.Client(timeout=30.0)
        self._owns_client = client is None

    # ------------------------------------------------------------------
    @staticmethod
    def _load_mapping() -> dict[str, Any]:
        if not MAPPING_PATH.exists():
            return {}
        with MAPPING_PATH.open(encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}

    def health_check(self) -> tuple[bool, str]:
        if not self.settings.sitecontroller_endpoint:
            return False, "KANOYA_SITECONTROLLER_ENDPOINT が未設定です"
        if not self.mapping.get("rooms"):
            return False, f"{MAPPING_PATH} に客室IDのマッピングがありません"
        return True, ""

    # ------------------------------------------------------------------
    def push_rates(self, updates: list[RateUpdate]) -> list[PushResult]:
        ok, reason = self.health_check()
        if not ok:
            raise ConnectorError(reason)

        results: list[PushResult] = []
        for i in range(0, len(updates), BATCH_SIZE):
            batch = updates[i : i + BATCH_SIZE]
            try:
                message = self._send(batch)
                results.extend(PushResult(update=u, status="ok", message=message) for u in batch)
            except ConnectorError as exc:
                logger.error("サイトコントローラー送信に失敗: %s", exc)
                results.extend(PushResult(update=u, status="error", message=str(exc)) for u in batch)
        return results

    def _send(self, batch: list[RateUpdate]) -> str:
        payload = self._build_payload(batch)
        auth = None
        if self.settings.sitecontroller_user:
            auth = (self.settings.sitecontroller_user, self.settings.sitecontroller_password)

        last_error = ""
        for attempt in range(1, MAX_RETRY + 1):
            try:
                response = self._client.post(
                    self.settings.sitecontroller_endpoint, json=payload, auth=auth
                )
            except httpx.HTTPError as exc:
                last_error = f"通信エラー: {exc}"
            else:
                if response.status_code < 300:
                    return f"{len(batch)}件 送信 (HTTP {response.status_code})"
                # 4xx は投げ直しても直らないので即座に諦める
                if response.status_code < 500:
                    raise ConnectorError(
                        f"HTTP {response.status_code}: {response.text[:200]}"
                    )
                last_error = f"HTTP {response.status_code}: {response.text[:200]}"

            if attempt < MAX_RETRY:
                time.sleep(2**attempt)

        raise ConnectorError(f"{MAX_RETRY}回試行しても送信できませんでした / {last_error}")

    def _build_payload(self, batch: list[RateUpdate]) -> dict[str, Any]:
        """ベンダのフォーマットへ変換する。

        ここがベンダ固有の唯一の場所。config/sitecontroller.yaml の
        rooms / plans マッピングを使って社内コードを先方のIDに置き換える。
        """

        rooms: dict[str, Any] = self.mapping.get("rooms", {})
        plans: dict[str, Any] = self.mapping.get("plans", {})
        default_plan = self.mapping.get("default_plan_code", "")

        items = []
        for u in batch:
            vendor_room = rooms.get(u.room_code)
            if vendor_room is None:
                raise ConnectorError(
                    f"客室コード {u.room_code} のサイトコントローラーIDが未定義です"
                )
            plan_code = u.plan_code or default_plan
            item: dict[str, Any] = {
                "date": u.stay_date.isoformat(),
                "roomTypeCode": vendor_room,
                "ratePlanCode": plans.get(plan_code, plan_code),
                "amount": int(u.price),
                "currency": u.currency,
            }
            if u.close_out is not None:
                item["closed"] = bool(u.close_out)
            items.append(item)

        return {
            "hotelCode": self.mapping.get("hotel_code", ""),
            "updates": items,
        }

    # ------------------------------------------------------------------
    def pull_inventory(self, stay_dates: list[date]) -> list[InventorySnapshot]:
        """在庫の取り込み。ベンダの参照APIが決まったら実装する。"""

        raise NotImplementedError(
            "在庫参照APIのエンドポイントが未定です。"
            "契約後に config/sitecontroller.yaml の inventory_endpoint を埋めて実装してください。"
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()
