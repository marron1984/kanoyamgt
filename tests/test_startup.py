"""設定が足りないときに、黙って落ちないこと。

サーバレスでは起動時の例外がそのまま関数のクラッシュになり、
利用者には FUNCTION_INVOCATION_FAILED としか出ない。
何を直せばいいのかが画面に出ることを、ここで固定しておく。
"""

from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient


def _fresh_app():
    from kanoyamgt import config
    from kanoyamgt import db as db_module
    from kanoyamgt.api import main as main_module

    config.get_settings.cache_clear()
    db_module._engine = None
    db_module._SessionLocal = None
    importlib.reload(main_module)
    return main_module


@pytest.fixture()
def serverless_without_database(monkeypatch, tmp_path):
    """DBを繋がずに Vercel へ上げてしまった状態。"""

    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("KANOYA_DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("KANOYA_ACCESS_PASSWORD", "pw")
    monkeypatch.setenv("KANOYA_SECRET_KEY", "k")
    module = _fresh_app()
    with TestClient(module.app) as client:
        yield client, module
    from kanoyamgt import config

    config.get_settings.cache_clear()


def test_missing_database_shows_what_to_fix_instead_of_crashing(serverless_without_database):
    client, _ = serverless_without_database

    page = client.get("/")
    assert page.status_code == 503
    assert "データベースが設定されていません" in page.text
    assert "Neon" in page.text


def test_health_reports_the_failure(serverless_without_database):
    client, _ = serverless_without_database
    response = client.get("/api/health")
    assert response.status_code == 503
    assert response.json()["status"] == "error"


def test_api_returns_json_not_html_when_misconfigured(serverless_without_database):
    client, _ = serverless_without_database
    response = client.get("/api/summary")
    assert response.status_code == 503
    assert "データベース" in response.json()["detail"]


def test_static_files_still_load_so_the_page_is_readable(serverless_without_database):
    client, _ = serverless_without_database
    assert client.get("/static/app.css").status_code == 200


def test_a_database_error_during_a_request_explains_the_missing_setup(db, monkeypatch):
    """テーブル未作成（kanoya init の実行忘れ）を名指しで伝えること。"""

    monkeypatch.setenv("KANOYA_ACCESS_PASSWORD", "pw")
    monkeypatch.setenv("KANOYA_SECRET_KEY", "k")
    monkeypatch.setenv("KANOYA_AUTO_MIGRATE", "false")
    module = _fresh_app()

    from sqlalchemy.exc import OperationalError

    def boom(*_args, **_kwargs):
        raise OperationalError("select 1", {}, Exception('relation "inventory" does not exist'))

    monkeypatch.setattr("kanoyamgt.services.recommend.latest_recommendations", boom)

    with TestClient(module.app) as client:
        client.post("/login", data={"password": "pw", "next": "/"}, follow_redirects=False)
        response = client.get("/api/calendar?days=3")
        assert response.status_code == 503
        assert "日次プライシング" in response.json()["action"]


def test_a_healthy_configuration_starts_normally(db, monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setenv("KANOYA_ACCESS_PASSWORD", "pw")
    monkeypatch.setenv("KANOYA_SECRET_KEY", "k")
    module = _fresh_app()

    with TestClient(module.app) as client:
        assert client.get("/api/health").json()["status"] == "ok"
        assert module.startup_error() == {}


def test_skipping_auto_migrate_does_not_touch_the_database_on_boot(db, monkeypatch):
    """コールドスタートのたびにDBを触らないこと。"""

    monkeypatch.setenv("KANOYA_AUTO_MIGRATE", "false")
    monkeypatch.setenv("KANOYA_ACCESS_PASSWORD", "pw")
    called = []

    module = _fresh_app()
    monkeypatch.setattr(module, "sync_competitors", lambda *_: called.append(1))

    with TestClient(module.app) as client:
        assert client.get("/api/health").status_code == 200
    assert called == []


def test_a_broken_config_file_does_not_crash_the_function(db, monkeypatch):
    """想定していない起動時の失敗も案内画面に変えること。

    lifespan から例外が出るとアプリが起動できず、
    サーバレスでは FUNCTION_INVOCATION_FAILED としか出なくなる。
    """

    monkeypatch.setenv("KANOYA_ACCESS_PASSWORD", "pw")
    monkeypatch.setenv("KANOYA_SECRET_KEY", "k")
    module = _fresh_app()

    def boom():
        raise ValueError("property.yaml が壊れています")

    monkeypatch.setattr(module, "_prepare", boom)

    with TestClient(module.app) as client:
        page = client.get("/")
        assert page.status_code == 503
        assert "起動処理に失敗しました" in page.text
        assert "property.yaml" in page.text
        assert client.get("/api/health").status_code == 503


def test_a_missing_database_driver_is_reported_not_raised(db, monkeypatch):
    """psycopg が入っていないときの ModuleNotFoundError も拾うこと。

    SQLAlchemy はドライバ不在を SQLAlchemyError ではなく
    ModuleNotFoundError で投げるので、狭い except では取り逃がす。
    """

    monkeypatch.setenv("KANOYA_ACCESS_PASSWORD", "pw")
    module = _fresh_app()

    def no_driver():
        raise ModuleNotFoundError("No module named 'psycopg'")

    monkeypatch.setattr(module, "_prepare", no_driver)

    with TestClient(module.app) as client:
        body = client.get("/api/summary").json()
        assert "起動処理に失敗しました" in body["detail"]


def test_the_debug_report_answers_even_when_misconfigured(serverless_without_database):
    """設定が足りないときこそ診断が要る。案内画面に置き換えられないこと。"""

    client, _ = serverless_without_database
    body = client.get("/api/debug").json()

    assert body["database"]["configured"] is False
    assert body["startup_error"]["title"] == "データベースが設定されていません"
    assert body["config_found"] is True
    assert body["build"]


def test_the_debug_report_never_prints_secret_values(serverless_without_database, monkeypatch):
    client, _ = serverless_without_database
    body = client.get("/api/debug").json()

    assert set(body["env_present"].values()) <= {True, False}
    assert "KANOYA_ACCESS_PASSWORD" in body["env_present"]
    assert "pw" not in str(body["env_present"])


def test_japanese_json_declares_utf8(serverless_without_database):
    """charset を書かないとブラウザで文字化けする。"""

    client, _ = serverless_without_database
    response = client.get("/api/summary")
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    assert "データベース" in response.json()["detail"]
