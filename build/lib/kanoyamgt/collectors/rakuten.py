"""楽天トラベル 空室検索API による競合レート収集。

公式 API を使う理由:
  OTA サイトの HTML スクレイピングは各社の利用規約で明確に禁止されている。
  楽天ウェブサービスは無償のアプリID発行で空室・料金が正規に取得でき、
  日次のレートショッピング用途としては十分な粒度がある。

  アプリID: https://webservice.rakuten.co.jp/
  レート制限は 1 秒 1 リクエスト程度を目安に間隔を空けている。
"""

from __future__ import annotations

import logging
import time
from datetime import date, timedelta
from typing import Any

import httpx

from ..config import get_area_config, get_competitors, get_settings
from .base import CollectedRate, CollectorError, RateCollector, SearchRequest, normalize_per_person

logger = logging.getLogger(__name__)

VACANT_SEARCH_URL = (
    "https://app.rakuten.co.jp/services/api/Travel/VacantHotelSearch/20170426"
)
KEYWORD_SEARCH_URL = (
    "https://app.rakuten.co.jp/services/api/Travel/KeywordHotelSearch/20170426"
)

# dailyCharge.chargeFlag: 0 = 一人あたり料金 / 1 = 一室あたり料金
# （API 仕様は改定されることがあるため、値が想定外なら一室あたりとして扱う）
CHARGE_FLAG_PER_PERSON = 0

REQUEST_INTERVAL_SEC = 1.1


class RakutenCollector(RateCollector):
    name = "rakuten"

    def __init__(self, client: httpx.Client | None = None) -> None:
        self._settings = get_settings()
        self._client = client or httpx.Client(timeout=20.0)
        self._owns_client = client is None

    # ------------------------------------------------------------------
    def available(self) -> tuple[bool, str]:
        if not self._settings.rakuten_application_id:
            return False, "KANOYA_RAKUTEN_APPLICATION_ID が未設定です"
        return True, ""

    def collect(self, request: SearchRequest) -> list[CollectedRate]:
        ok, reason = self.available()
        if not ok:
            raise CollectorError(reason)

        competitors = [c for c in get_competitors() if c.rakuten_hotel_no]
        results: list[CollectedRate] = []

        for stay_date in request.stay_dates:
            if competitors:
                for comp in competitors:
                    payload = self._request_vacant(
                        stay_date,
                        request,
                        {"hotelNo": comp.rakuten_hotel_no},
                    )
                    results.extend(
                        self._parse(payload, stay_date, request, fallback_code=comp.code)
                    )
            else:
                # 施設番号が1件も登録されていないときはエリア一括で拾う
                area = get_area_config()
                payload = self._request_vacant(
                    stay_date,
                    request,
                    {
                        "largeClassCode": area.get("large_class_code", "japan"),
                        "middleClassCode": area.get("middle_class_code", "nara"),
                        "smallClassCode": area.get("small_class_code", "nara"),
                        "minCharge": area.get("min_charge"),
                        "maxCharge": area.get("max_charge"),
                    },
                )
                results.extend(self._parse(payload, stay_date, request))

        return results

    # ------------------------------------------------------------------
    def _request_vacant(
        self, stay_date: date, request: SearchRequest, extra: dict[str, Any]
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "applicationId": self._settings.rakuten_application_id,
            "format": "json",
            "formatVersion": 2,
            "checkinDate": stay_date.isoformat(),
            "checkoutDate": (stay_date + timedelta(days=request.los)).isoformat(),
            "adultNum": request.occupancy,
            "responseType": "small",
            "datumType": 1,
        }
        if self._settings.rakuten_affiliate_id:
            params["affiliateId"] = self._settings.rakuten_affiliate_id
        params.update({k: v for k, v in extra.items() if v not in (None, "")})

        time.sleep(REQUEST_INTERVAL_SEC)
        response = self._client.get(VACANT_SEARCH_URL, params=params)

        if response.status_code == 404:
            # 空室なし = 404 を返す仕様。エラーではなく「満室」として扱う。
            logger.info("楽天API: %s は空室なし（404）", stay_date)
            return {}
        if response.status_code == 429:
            raise CollectorError("楽天APIのレート制限に達しました。実行間隔を空けてください。")
        if response.status_code >= 400:
            raise CollectorError(
                f"楽天APIエラー {response.status_code}: {response.text[:200]}"
            )
        return response.json()

    def _parse(
        self,
        payload: dict[str, Any],
        stay_date: date,
        request: SearchRequest,
        fallback_code: str | None = None,
    ) -> list[CollectedRate]:
        hotels = payload.get("hotels") or []
        out: list[CollectedRate] = []

        for entry in hotels:
            # formatVersion=2 では hotels[i] が配列、1 では {"hotel": [...]}
            blocks = entry if isinstance(entry, list) else entry.get("hotel", [])
            basic: dict[str, Any] = {}
            rooms: list[Any] = []
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                if "hotelBasicInfo" in block:
                    basic = block["hotelBasicInfo"]
                if "roomInfo" in block:
                    rooms.append(block["roomInfo"])

            if not basic:
                continue
            hotel_no = str(basic.get("hotelNo", ""))
            hotel_name = basic.get("hotelName", "")
            code = fallback_code or self._code_for(hotel_no) or f"rakuten_{hotel_no}"

            for room_info in rooms:
                parsed = self._parse_room(room_info, stay_date, request)
                if parsed is None:
                    continue
                per_person, raw_price, room_name, plan_name, meal = parsed
                out.append(
                    CollectedRate(
                        source=self.name,
                        competitor_code=code,
                        competitor_name=hotel_name,
                        stay_date=stay_date,
                        price_per_person=per_person,
                        raw_price=raw_price,
                        occupancy=request.occupancy,
                        los=request.los,
                        plan_name=plan_name,
                        room_name=room_name,
                        meal_type=meal,
                        is_available=True,
                        payload={"hotelNo": hotel_no},
                    )
                )

        return out

    @staticmethod
    def _parse_room(
        room_info: list[dict[str, Any]], stay_date: date, request: SearchRequest
    ) -> tuple[float, float, str | None, str | None, str | None] | None:
        basic: dict[str, Any] = {}
        charges: list[dict[str, Any]] = []
        for block in room_info:
            if not isinstance(block, dict):
                continue
            if "roomBasicInfo" in block:
                basic = block["roomBasicInfo"]
            if "dailyCharge" in block:
                charges.append(block["dailyCharge"])

        if not charges:
            return None

        target = next(
            (c for c in charges if c.get("stayDate") == stay_date.isoformat()), charges[0]
        )
        total = target.get("total") or target.get("rakutenCharge")
        if not total:
            return None

        per_person_flag = target.get("chargeFlag") == CHARGE_FLAG_PER_PERSON
        per_person = normalize_per_person(
            float(total), request.occupancy, request.los, per_person=per_person_flag
        )

        meal = None
        with_dinner = basic.get("withDinnerFlag")
        with_breakfast = basic.get("withBreakfastFlag")
        if with_dinner and with_breakfast:
            meal = "夕朝食付"
        elif with_breakfast:
            meal = "朝食付"
        elif with_dinner:
            meal = "夕食付"
        elif with_dinner is not None:
            meal = "食事なし"

        return (
            per_person,
            float(total),
            basic.get("roomName"),
            basic.get("planName"),
            meal,
        )

    @staticmethod
    def _code_for(hotel_no: str) -> str | None:
        for comp in get_competitors():
            if comp.rakuten_hotel_no and str(comp.rakuten_hotel_no) == hotel_no:
                return comp.code
        return None

    # ------------------------------------------------------------------
    def resolve_hotel_no(self, keyword: str) -> list[dict[str, Any]]:
        """施設名から楽天のホテル番号を引く（competitors.yaml の初期設定用）。"""

        ok, reason = self.available()
        if not ok:
            raise CollectorError(reason)

        params = {
            "applicationId": self._settings.rakuten_application_id,
            "format": "json",
            "formatVersion": 2,
            "keyword": keyword,
            "hits": 5,
        }
        time.sleep(REQUEST_INTERVAL_SEC)
        response = self._client.get(KEYWORD_SEARCH_URL, params=params)
        if response.status_code >= 400:
            return []

        out = []
        for entry in response.json().get("hotels") or []:
            blocks = entry if isinstance(entry, list) else entry.get("hotel", [])
            for block in blocks:
                if isinstance(block, dict) and "hotelBasicInfo" in block:
                    info = block["hotelBasicInfo"]
                    out.append(
                        {
                            "hotel_no": str(info.get("hotelNo", "")),
                            "name": info.get("hotelName", ""),
                            "address": f"{info.get('address1', '')}{info.get('address2', '')}",
                        }
                    )
        return out

    def close(self) -> None:
        if self._owns_client:
            self._client.close()
