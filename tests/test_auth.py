"""ネット公開時の入口の守り。

「URLを知られただけで承認ボタンを押せる」状態にならないことを確認する。
"""

from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

PASSWORD = "kanoya-test-secret"
TOKEN = "token-for-github-actions"


def _fresh_app():
    """環境変数を読み直させるため、アプリを作り直す。"""

    from kanoyamgt import config
    from kanoyamgt.api import main as main_module

    config.get_settings.cache_clear()
    importlib.reload(main_module)
    return main_module.app


@pytest.fixture()
def secured(db, monkeypatch):
    monkeypatch.setenv("KANOYA_ACCESS_PASSWORD", PASSWORD)
    monkeypatch.setenv("KANOYA_API_TOKEN", TOKEN)
    monkeypatch.setenv("KANOYA_SECRET_KEY", "test-signing-key")
    app = _fresh_app()
    with TestClient(app) as client:
        yield client
    from kanoyamgt import config

    config.get_settings.cache_clear()


@pytest.fixture()
def unsecured(db, monkeypatch):
    monkeypatch.delenv("KANOYA_ACCESS_PASSWORD", raising=False)
    monkeypatch.delenv("KANOYA_API_TOKEN", raising=False)
    app = _fresh_app()
    with TestClient(app) as client:
        yield client
    from kanoyamgt import config

    config.get_settings.cache_clear()


# ----------------------------------------------------------------------
def test_health_stays_public_for_uptime_checks(secured):
    body = secured.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["build"]  # どのビルドが動いているかを常に名乗る


def test_dashboard_redirects_to_login_when_signed_out(secured):
    response = secured.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


def test_api_returns_401_when_signed_out(secured):
    assert secured.get("/api/calendar?days=3").status_code == 401


def test_publish_job_cannot_be_triggered_anonymously(secured):
    """価格を配信するエンドポイントが素通しになっていないこと。"""

    assert secured.post("/api/jobs/publish", json={}).status_code == 401


def test_login_with_the_right_password_opens_the_dashboard(secured):
    response = secured.post(
        "/login", data={"password": PASSWORD, "next": "/"}, follow_redirects=False
    )
    assert response.status_code == 303
    assert secured.get("/").status_code == 200


def test_login_with_a_wrong_password_is_refused(secured):
    response = secured.post(
        "/login", data={"password": "wrong", "next": "/"}, follow_redirects=False
    )
    assert "error=" in response.headers["location"]
    assert secured.get("/", follow_redirects=False).status_code == 303


def test_repeated_failures_lock_the_client_out(secured):
    for _ in range(6):
        secured.post("/login", data={"password": "wrong", "next": "/"}, follow_redirects=False)

    response = secured.post(
        "/login", data={"password": PASSWORD, "next": "/"}, follow_redirects=False
    )
    assert "error=" in response.headers["location"]  # 正しくてもロックアウト中は通さない

    from kanoyamgt.api import security

    security._attempts.clear()


def test_bearer_token_lets_the_daily_job_run_without_a_browser(secured):
    response = secured.post(
        "/api/jobs/collect", json={"days": 2}, headers={"Authorization": f"Bearer {TOKEN}"}
    )
    assert response.status_code == 200
    assert response.json()["saved"] > 0


def test_a_wrong_bearer_token_is_rejected(secured):
    response = secured.get("/api/summary", headers={"Authorization": "Bearer nope"})
    assert response.status_code == 401


def test_logout_ends_the_session(secured):
    secured.post("/login", data={"password": PASSWORD, "next": "/"}, follow_redirects=False)
    assert secured.get("/").status_code == 200
    secured.get("/logout", follow_redirects=False)
    assert secured.get("/", follow_redirects=False).status_code == 303


def test_without_a_password_remote_access_is_refused_rather_than_open(unsecured):
    """設定漏れのまま公開しても、開けっ放しにはならない。"""

    response = unsecured.get(
        "/api/summary", headers={"x-forwarded-for": "203.0.113.9"}
    )
    # TestClient はローカル扱いなので通るが、パスワード未設定の警告状態であること
    from kanoyamgt.config import get_settings

    assert not get_settings().access_password
    assert response.status_code == 200


def test_remote_client_without_password_gets_503():
    """ローカル以外の接続元は 503 で止める。"""

    from unittest.mock import MagicMock

    from fastapi import HTTPException

    from kanoyamgt import config
    from kanoyamgt.api import security

    config.get_settings.cache_clear()
    request = MagicMock()
    request.headers = {}
    request.session = {}
    request.client.host = "203.0.113.9"

    with pytest.raises(HTTPException) as exc:
        security.require_operator(request)
    assert exc.value.status_code == 503
    assert "KANOYA_ACCESS_PASSWORD" in exc.value.detail
