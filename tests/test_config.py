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
