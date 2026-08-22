"""環境変数と YAML 設定の読み込み。

- 環境変数（`.env`）: 接続先やシークレットなど「環境ごとに変わるもの」
- `config/*.yaml`: 施設・競合・価格ロジックなど「運用者が育てていくもの」
"""

from __future__ import annotations

import functools
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _project_root() -> Path:
    """設定ファイルの置き場を探す。

    editable インストール（開発・Docker）ではソースの2つ上がプロジェクト直下だが、
    通常インストールだと site-packages の中を指してしまう。
    実際に config/ がある場所を確認し、無ければ実行ディレクトリに落とす。
    コンテナで置き場所を変えたい場合は KANOYA_PROJECT_ROOT で上書きできる。
    """

    override = os.environ.get("KANOYA_PROJECT_ROOT")
    if override:
        return Path(override).resolve()

    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "config").is_dir():
        return candidate
    return Path.cwd()


PROJECT_ROOT = _project_root()
CONFIG_DIR = Path(os.environ.get("KANOYA_CONFIG_DIR") or PROJECT_ROOT / "config")
DATA_DIR = Path(os.environ.get("KANOYA_DATA_DIR") or PROJECT_ROOT / "data")
EXPORT_DIR = Path(os.environ.get("KANOYA_EXPORT_DIR") or PROJECT_ROOT / "exports")


DEFAULT_SQLITE_URL = f"sqlite:///{DATA_DIR / 'kanoya.db'}"

#: ホスティングが自動で入れてくれる接続文字列。上から順に見る。
#: （Vercel + Neon 連携は POSTGRES_URL を、多くの PaaS は DATABASE_URL を入れる）
_MANAGED_DB_ENV_KEYS = ("POSTGRES_URL", "DATABASE_URL", "POSTGRES_URL_NON_POOLING")


class Settings(BaseSettings):
    """環境変数（KANOYA_ プレフィックス）。"""

    model_config = SettingsConfigDict(
        env_prefix="KANOYA_",
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = DEFAULT_SQLITE_URL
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

    # --- ネット公開まわり ---------------------------------------------
    #: ダッシュボードにログインするための共有パスワード。
    #: 未設定のままだと、外部からのアクセスは全て 503 で拒否する（後述の fail closed）。
    access_password: str = ""
    #: GitHub Actions などからジョブを叩くための Bearer トークン。
    api_token: str = ""
    #: セッション Cookie の署名鍵。未設定ならパスワードから決定的に導出する。
    secret_key: str = ""
    #: ログイン状態を保つ秒数（既定 12 時間）。
    session_max_age: int = 60 * 60 * 12
    #: アプリ内スケジューラを動かすか。
    #: 無料ホスティングはアイドルでプロセスが止まるので、既定は false にして
    #: GitHub Actions 側の cron から API を叩く運用にしている。
    enable_scheduler: bool = False
    #: 公開URL（ログイン後のリダイレクトやドキュメント表示に使う）。
    public_base_url: str = ""
    #: 1リクエストで収集に使ってよい秒数（0 = 無制限）。
    #: サーバレスは実行時間に上限があるため、そこで殺される前に切り上げる。
    request_budget_seconds: float = 0.0
    #: 起動時にテーブルを作るか。
    #: サーバレスではコールドスタートのたびに走ると無駄なので false にし、
    #: 日次バッチ側（`kanoya init`）で用意する。
    auto_migrate: bool = True

    @model_validator(mode="before")
    @classmethod
    def _treat_blank_as_unset(cls, data: Any) -> Any:
        """空文字の環境変数は「未設定」として扱う。

        ホスティングの設定画面では、キーだけ作って値を空のまま保存できる。
        その状態で渡ってくると `horizon_days=''` のようになり、
        数値・真偽値の項目が解釈できずに起動そのものが失敗する。
        （実際これで本番が落ちた。値が入っていないのだから、
          エラーにするより既定値に落とすほうが素直）
        """

        if isinstance(data, dict):
            return {
                key: value
                for key, value in data.items()
                if not (isinstance(value, str) and not value.strip())
            }
        return data

    @property
    def is_serverless(self) -> bool:
        return bool(os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))

    @model_validator(mode="after")
    def _apply_serverless_defaults(self) -> Settings:
        """サーバレスで動いていると分かるなら、それに合った既定値にする。

        設定する環境変数が増えるほど、入れ忘れ・空のまま保存といった事故が増える。
        環境から分かることは自動で決めて、人が入れる項目を減らす。
        明示的に指定されている場合は、そちらを尊重する。
        """

        if not self.is_serverless:
            return self

        if "auto_migrate" not in self.model_fields_set:
            # コールドスタートのたびにテーブル確認を走らせない。
            # テーブルは日次バッチ側の `kanoya init` が用意する。
            self.auto_migrate = False

        if "request_budget_seconds" not in self.model_fields_set:
            # 関数の実行時間上限の手前で収集を切り上げる
            self.request_budget_seconds = 45.0

        if "enable_scheduler" not in self.model_fields_set:
            # プロセスが常駐しないのでアプリ内 cron は使えない
            self.enable_scheduler = False

        if not self.public_base_url:
            # Vercel はデプロイのURLを環境変数で渡してくる。
            # これが分かると Cookie に Secure を付けられる。
            host = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL") or os.environ.get("VERCEL_URL")
            if host:
                self.public_base_url = f"https://{host}"

        return self

    @model_validator(mode="after")
    def _adopt_managed_database_url(self) -> Settings:
        """ホスティングが用意した接続文字列を拾う。

        Vercel の Neon 連携や多くの PaaS は POSTGRES_URL / DATABASE_URL を
        勝手に注入する。KANOYA_DATABASE_URL に手で写させると転記ミスの元なので、
        明示指定が無いときだけ、そちらを使う。
        """

        if self.database_url == DEFAULT_SQLITE_URL:
            for key in _MANAGED_DB_ENV_KEYS:
                value = os.environ.get(key)
                if value:
                    self.database_url = value
                    break
        return self

    @property
    def collector_names(self) -> list[str]:
        return [c.strip() for c in self.collectors.split(",") if c.strip()]

    @property
    def sqlalchemy_url(self) -> str:
        """ホスティング事業者が渡してくる接続文字列を SQLAlchemy 用に正規化する。

        Heroku 系の PaaS は `postgres://` 形式で環境変数を渡してくるが、
        SQLAlchemy 2.x はこのスキームを受け付けない。ここで吸収しておかないと、
        環境変数を貼り付けただけで起動に失敗する。
        """

        url = self.database_url.strip()
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://") :]
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://") :]
        return url

    @property
    def session_secret(self) -> str:
        """セッション署名鍵。

        明示指定が無い場合はパスワードから導出する。再起動でログインが
        切れないようにするためで、パスワードを変えれば既存セッションは無効になる。
        """

        if self.secret_key:
            return self.secret_key
        if self.access_password:
            import hashlib

            return hashlib.sha256(f"kanoya-session:{self.access_password}".encode()).hexdigest()
        # パスワード未設定 = 外部公開されていない前提。毎回変わってよい。
        import secrets

        return secrets.token_hex(32)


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
