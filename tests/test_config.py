"""接続文字列と設定の解決。

ホスティングの設定画面で環境変数を1つ写し間違えるだけで起動しなくなるので、
そこの吸収はテストで固めておく。
"""

from __future__ import annotations

import pytest

from kanoyamgt import config


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in ("KANOYA_DATABASE_URL", "POSTGRES_URL", "DATABASE_URL", "POSTGRES_URL_NON_POOLING"):
        monkeypatch.delenv(key, raising=False)
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()


def test_defaults_to_local_sqlite():
    assert config.get_settings().database_url == config.DEFAULT_SQLITE_URL


def test_picks_up_the_url_the_hosting_injected(monkeypatch):
    """Vercel + Neon 連携は POSTGRES_URL を勝手に入れる。手で写させない。"""

    monkeypatch.setenv("POSTGRES_URL", "postgres://u:p@ep-x.neon.tech/kanoya")
    config.get_settings.cache_clear()
    assert get_url() == "postgresql+psycopg://u:p@ep-x.neon.tech/kanoya"


def test_generic_database_url_also_works(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db.example/kanoya")
    config.get_settings.cache_clear()
    assert get_url() == "postgresql+psycopg://u:p@db.example/kanoya"


def test_an_explicit_setting_beats_the_injected_one(monkeypatch):
    monkeypatch.setenv("KANOYA_DATABASE_URL", "sqlite:///explicit.db")
    monkeypatch.setenv("POSTGRES_URL", "postgres://u:p@ep-x.neon.tech/kanoya")
    config.get_settings.cache_clear()
    assert get_url() == "sqlite:///explicit.db"


def test_sqlalchemy_url_rewrites_the_legacy_postgres_scheme(monkeypatch):
    """postgres:// のままだと SQLAlchemy 2.x が受け付けない。"""

    monkeypatch.setenv("KANOYA_DATABASE_URL", "postgres://u:p@h/db")
    config.get_settings.cache_clear()
    assert get_url().startswith("postgresql+psycopg://")


def test_session_secret_is_stable_for_the_same_password(monkeypatch):
    """再起動でログインが切れないこと。"""

    monkeypatch.setenv("KANOYA_ACCESS_PASSWORD", "hello")
    config.get_settings.cache_clear()
    first = config.get_settings().session_secret
    config.get_settings.cache_clear()
    assert config.get_settings().session_secret == first


def test_changing_the_password_invalidates_existing_sessions(monkeypatch):
    monkeypatch.setenv("KANOYA_ACCESS_PASSWORD", "hello")
    config.get_settings.cache_clear()
    first = config.get_settings().session_secret

    monkeypatch.setenv("KANOYA_ACCESS_PASSWORD", "goodbye")
    config.get_settings.cache_clear()
    assert config.get_settings().session_secret != first


def get_url() -> str:
    return config.get_settings().sqlalchemy_url


def test_blank_env_vars_fall_back_to_defaults(monkeypatch):
    """ホスティングの設定画面で値を空のまま保存されても起動できること。

    実際にこれで本番が落ちた。空文字は「未設定」として扱う。
    """

    for key in (
        "KANOYA_HORIZON_DAYS",
        "KANOYA_AUTO_PUBLISH",
        "KANOYA_AUTO_MIGRATE",
        "KANOYA_ENABLE_SCHEDULER",
        "KANOYA_REQUEST_BUDGET_SECONDS",
        "KANOYA_SESSION_MAX_AGE",
        "KANOYA_TIMEZONE",
    ):
        monkeypatch.setenv(key, "")
    config.get_settings.cache_clear()

    settings = config.get_settings()
    assert settings.horizon_days == 120
    assert settings.auto_publish is False
    assert settings.auto_migrate is True
    assert settings.enable_scheduler is False
    assert settings.request_budget_seconds == 0.0
    assert settings.session_max_age == 60 * 60 * 12
    assert settings.timezone == "Asia/Tokyo"


def test_whitespace_only_is_also_treated_as_unset(monkeypatch):
    monkeypatch.setenv("KANOYA_HORIZON_DAYS", "   ")
    config.get_settings.cache_clear()
    assert config.get_settings().horizon_days == 120


def test_real_values_are_still_honoured(monkeypatch):
    monkeypatch.setenv("KANOYA_HORIZON_DAYS", "60")
    monkeypatch.setenv("KANOYA_AUTO_PUBLISH", "true")
    monkeypatch.setenv("KANOYA_REQUEST_BUDGET_SECONDS", "45")
    config.get_settings.cache_clear()

    settings = config.get_settings()
    assert settings.horizon_days == 60
    assert settings.auto_publish is True
    assert settings.request_budget_seconds == 45.0


def test_a_blank_database_url_does_not_become_an_empty_connection_string(monkeypatch):
    """空文字がそのまま接続文字列になると、意味不明なエラーで落ちる。"""

    monkeypatch.setenv("KANOYA_DATABASE_URL", "")
    config.get_settings.cache_clear()
    assert config.get_settings().database_url == config.DEFAULT_SQLITE_URL


def test_a_blank_database_url_still_lets_the_hosting_value_win(monkeypatch):
    monkeypatch.setenv("KANOYA_DATABASE_URL", "")
    monkeypatch.setenv("POSTGRES_URL", "postgres://u:p@ep-x.neon.tech/kanoya")
    config.get_settings.cache_clear()
    assert get_url() == "postgresql+psycopg://u:p@ep-x.neon.tech/kanoya"


class TestServerlessDefaults:
    """サーバレスだと分かるなら、そこに合った既定値を自動で使う。

    人が入れる環境変数が増えるほど事故が増えるので、
    環境から分かることは自動で決める。
    """

    @pytest.fixture(autouse=True)
    def _on_vercel(self, monkeypatch):
        monkeypatch.setenv("VERCEL", "1")
        monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "kanoyamgt.vercel.app")
        config.get_settings.cache_clear()
        yield
        config.get_settings.cache_clear()

    def test_migrations_are_left_to_the_batch(self):
        """コールドスタートのたびにテーブル確認を走らせない。"""

        assert config.get_settings().auto_migrate is False

    def test_collection_gets_a_time_budget(self):
        """関数の実行時間上限の手前で切り上げる。"""

        assert config.get_settings().request_budget_seconds == 45.0

    def test_the_in_app_scheduler_stays_off(self):
        assert config.get_settings().enable_scheduler is False

    def test_the_public_url_is_taken_from_the_platform(self):
        """Cookie に Secure を付けるために URL が要る。手で入れさせない。"""

        assert config.get_settings().public_base_url == "https://kanoyamgt.vercel.app"

    def test_explicit_settings_still_win(self, monkeypatch):
        monkeypatch.setenv("KANOYA_AUTO_MIGRATE", "true")
        monkeypatch.setenv("KANOYA_REQUEST_BUDGET_SECONDS", "10")
        monkeypatch.setenv("KANOYA_PUBLIC_BASE_URL", "https://example.test")
        config.get_settings.cache_clear()

        settings = config.get_settings()
        assert settings.auto_migrate is True
        assert settings.request_budget_seconds == 10.0
        assert settings.public_base_url == "https://example.test"

    def test_only_the_password_is_actually_required(self, monkeypatch):
        """Vercel 側で人が入れる必要があるのはパスワードだけ。"""

        monkeypatch.setenv("KANOYA_ACCESS_PASSWORD", "secret")
        config.get_settings.cache_clear()

        settings = config.get_settings()
        assert settings.access_password == "secret"
        assert settings.session_secret  # パスワードから導出される
        assert settings.timezone == "Asia/Tokyo"
        assert settings.connector == "csv"
        assert settings.horizon_days == 120


def test_local_runs_are_unaffected(monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    config.get_settings.cache_clear()
    settings = config.get_settings()
    assert settings.auto_migrate is True
    assert settings.request_budget_seconds == 0.0
