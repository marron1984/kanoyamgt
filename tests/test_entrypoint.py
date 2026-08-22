"""サーバレスのエントリポイント。

アプリの import そのものが失敗したときに、Vercel の
「FUNCTION_INVOCATION_FAILED」ではなく原因が読める画面が出ること。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def entrypoint():
    sys.path.insert(0, str(REPO_ROOT / "api"))
    import index

    yield index
    sys.path.remove(str(REPO_ROOT / "api"))


def test_it_exposes_the_real_app_when_everything_is_fine(entrypoint):
    from fastapi import FastAPI

    assert isinstance(entrypoint.app, FastAPI)
    assert entrypoint._STARTUP_TRACEBACK == ""


def test_the_bundle_report_checks_what_actually_shipped(entrypoint):
    report = dict(entrypoint._bundle_report())
    assert report["src/kanoyamgt"] == "OK"
    assert report["config/property.yaml"] == "OK"
    assert "fastapi: OK" in report["依存パッケージ"]


def test_the_report_never_prints_secret_values(entrypoint, monkeypatch):
    """環境変数は「設定済み/未設定」だけ。値そのものは出さない。"""

    monkeypatch.setenv("KANOYA_ACCESS_PASSWORD", "super-secret-value")
    monkeypatch.setenv("KANOYA_DATABASE_URL", "postgres://user:hunter2@host/db")
    rendered = entrypoint._failure_html()
    assert "super-secret-value" not in rendered
    assert "hunter2" not in rendered
    assert "設定済み" in rendered


def test_the_fallback_serves_a_readable_page(entrypoint, monkeypatch):
    monkeypatch.setattr(entrypoint, "_STARTUP_TRACEBACK", "ImportError: no module named kanoyamgt")

    with TestClient(entrypoint._fallback_app) as client:
        page = client.get("/")
        assert page.status_code == 500
        assert "アプリを起動できませんでした" in page.text
        assert "no module named kanoyamgt" in page.text

        health = client.get("/api/health")
        assert health.status_code == 500
        assert health.json()["status"] == "error"


def test_the_fallback_names_the_likely_cause(entrypoint, monkeypatch):
    """デプロイに src/ が入っていないケースを名指しできること。"""

    original = entrypoint._bundle_report
    monkeypatch.setattr(
        entrypoint,
        "_bundle_report",
        lambda: [(k, "見つからない" if k == "src/kanoyamgt" else v) for k, v in original()],
    )
    assert "includeFiles" in entrypoint._hint()


def test_the_fallback_flags_an_old_python(entrypoint, monkeypatch):
    monkeypatch.setattr(entrypoint.sys, "version_info", (3, 9, 0))
    assert "Python" in entrypoint._hint()
    assert "3.12" in entrypoint._hint()


def test_the_fallback_is_recognised_as_an_asgi_app(entrypoint):
    """Vercel は app.__call__ がコルーチン関数かで ASGI/WSGI を判定する。

    素の async 関数だと __call__ が method-wrapper になり WSGI と誤判定され、
    診断画面を出す前に関数ごとクラッシュする。ここを踏んで一度ハマったので固定する。
    """

    import inspect

    assert inspect.iscoroutinefunction(entrypoint._fallback_app.__call__)
    assert inspect.iscoroutinefunction(entrypoint.app.__call__)


def test_the_traceback_is_escaped(entrypoint, monkeypatch):
    monkeypatch.setattr(entrypoint, "_STARTUP_TRACEBACK", "<script>alert(1)</script>")
    rendered = entrypoint._failure_html()
    assert "<script>alert(1)</script>" not in rendered
    assert "&lt;script&gt;" in rendered
