"""環境変数と YAML 設定の読み込み。

- 環境変数（`.env`）: 接続先やシークレットなど「環境ごとに変わるもの」
- `config/*.yaml`: 施設・競合・価格ロジックなど「運用者が育てていくもの」
"""

from __future__ import annotations

import functools
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"
EXPORT_DIR = PROJECT_ROOT / "exports"


class Settings(BaseSettings):
    """環境変数（KANOYA_ プレフィックス）。"""

    model_config = SettingsConfigDict(
        env_prefix="KANOYA_",
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = f"sqlite:///{DATA_DIR / 'kanoya.db'}"
    collectors: str = "sample"
    rakuten_application_id: str = ""
    rakuten_affiliate_id: str = ""
    horizon_days: int = 120
    connector: str = "csv"
    sitecontroller_endpoint: str = ""
    sitecontroller_user: str = ""
    sitecontroller_password: str = ""
    auto_publish: bool = False
    timezone: str = "Asia/Tokyo"

    @property
    def collector_names(self) -> list[str]:
        return [c.strip() for c in self.collectors.split(",") if c.strip()]


@functools.lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def _load_yaml(name: str) -> dict[str, Any]:
    path = CONFIG_DIR / name
    if not path.exists():
        raise FileNotFoundError(f"設定ファイルが見つかりません: {path}")
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@dataclass(frozen=True)
class RoomConfig:
    code: str
    name: str
    capacity: int
    base_rate: float
    floor_rate: float
    ceiling_rate: float


@dataclass(frozen=True)
class PropertyConfig:
    code: str
    name: str
    address: str
    timezone: str
    rate_basis: str
    default_occupancy: int
    meal_plan: str
    external_ids: dict[str, str]
    rooms: list[RoomConfig]
    parity: dict[str, Any] = field(default_factory=dict)

    def room(self, code: str) -> RoomConfig:
        for r in self.rooms:
            if r.code == code:
                return r
        raise KeyError(f"未定義の客室コードです: {code}")

    @property
    def total_rooms(self) -> int:
        return len(self.rooms)


@dataclass(frozen=True)
class CompetitorConfig:
    code: str
    name: str
    tier: str
    weight: float
    rakuten_hotel_no: str = ""
    note: str = ""


@functools.lru_cache(maxsize=1)
def get_property() -> PropertyConfig:
    raw = _load_yaml("property.yaml")
    rooms = [RoomConfig(**r) for r in raw.get("rooms", [])]
    if not rooms:
        raise ValueError("config/property.yaml に rooms が1件も定義されていません")
    return PropertyConfig(
        code=raw["code"],
        name=raw["name"],
        address=raw.get("address", ""),
        timezone=raw.get("timezone", "Asia/Tokyo"),
        rate_basis=raw.get("rate_basis", "per_room_per_night"),
        default_occupancy=int(raw.get("default_occupancy", 2)),
        meal_plan=raw.get("meal_plan", ""),
        external_ids={k: str(v) for k, v in (raw.get("external_ids") or {}).items()},
        rooms=rooms,
        parity=raw.get("parity") or {},
    )


@functools.lru_cache(maxsize=1)
def get_competitors() -> list[CompetitorConfig]:
    raw = _load_yaml("competitors.yaml")
    return [CompetitorConfig(**c) for c in raw.get("competitors", [])]


@functools.lru_cache(maxsize=1)
def get_area_config() -> dict[str, Any]:
    return _load_yaml("competitors.yaml").get("area", {})


@functools.lru_cache(maxsize=1)
def get_pricing_config() -> dict[str, Any]:
    return _load_yaml("pricing.yaml")


@functools.lru_cache(maxsize=1)
def get_events_config() -> dict[str, Any]:
    return _load_yaml("events.yaml")


def reload_configs() -> None:
    """YAML を編集した後にキャッシュを捨てる（API から設定を再読込するとき用）。"""

    for fn in (
        get_property,
        get_competitors,
        get_area_config,
        get_pricing_config,
        get_events_config,
        get_settings,
    ):
        fn.cache_clear()
