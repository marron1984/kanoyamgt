"""テスト共通の下ごしらえ。

本番の DB を触らないよう、テストごとに一時ファイルの SQLite を張り替える。
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest


@pytest.fixture()
def db(tmp_path, monkeypatch):
    """テスト専用の空 DB を用意して、モジュール側のキャッシュを差し替える。"""

    monkeypatch.setenv("KANOYA_DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("KANOYA_COLLECTORS", "sample")
    monkeypatch.setenv("KANOYA_HORIZON_DAYS", "30")
    monkeypatch.setenv("KANOYA_CONNECTOR", "dryrun")
    monkeypatch.setenv("KANOYA_AUTO_PUBLISH", "false")

    from kanoyamgt import config
    from kanoyamgt import db as db_module

    config.get_settings.cache_clear()
    db_module._engine = None
    db_module._SessionLocal = None
    db_module.init_db()

    yield db_module

    db_module._engine = None
    db_module._SessionLocal = None
    config.get_settings.cache_clear()


@pytest.fixture()
def session(db):
    with db.session_scope() as s:
        yield s


@pytest.fixture()
def today() -> date:
    return date(2026, 9, 1)


@pytest.fixture()
def stay_dates(today) -> list[date]:
    return [today + timedelta(days=i) for i in range(15)]
