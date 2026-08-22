"""デプロイ診断エンドポイント（/api/debug）。

アプリ本体が起動できないときの最後の手段なので、
「依存が壊れていても動く」「秘密を出さない」の2点を固定しておく。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def diag():
    sys.path.insert(0, str(REPO_ROOT / "api"))
    import debug

    yield debug
    sys.path.remove(str(REPO_ROOT / "api"))


def test_it_only_uses_the_standard_library(diag):
    """依存のインストールが失敗していても応答できること。"""

    source = (REPO_ROOT / "api" / "debug.py").read_text(encoding="utf-8")
    for third_party in ("fastapi", "sqlalchemy", "pydantic", "import yaml", "starlette"):
        assert f"import {third_party}" not in source


def test_it_reports_what_actually_shipped(diag):
    report = diag.collect()
    assert report["has_src_package"] is True
    assert report["has_config_dir"] is True
    assert "property.yaml" in report["config_files"]
    assert report["packages"]["fastapi"] == "OK"
    assert report["app_import"]["ok"] is True


def test_it_reports_only_whether_env_vars_are_set(diag, monkeypatch):
    monkeypatch.setenv("KANOYA_ACCESS_PASSWORD", "super-secret-value")
    report = diag.collect()
    assert report["env_present"]["KANOYA_ACCESS_PASSWORD"] is True
    assert "super-secret-value" not in str(report)


def test_secret_values_are_scrubbed_from_tracebacks(diag, monkeypatch):
    monkeypatch.setenv("KANOYA_DATABASE_URL", "postgres://user:hunter2secret@host/db")
    text = "OperationalError: could not connect to postgres://user:hunter2secret@host/db"
    assert "hunter2secret" not in diag._scrub(text)
    assert "***" in diag._scrub(text)


def test_it_names_an_old_python(diag, monkeypatch):
    monkeypatch.setattr(diag.sys, "version_info", (3, 9, 0))
    assert diag.collect()["python_ok"] is False


def test_it_still_answers_when_the_app_cannot_be_imported(diag, monkeypatch):
    def broken(_name):
        raise ImportError("no module named kanoyamgt")

    monkeypatch.setattr(diag, "_app_import", lambda: {"ok": False, "traceback": "boom"})
    report = diag.collect()
    assert report["app_import"]["ok"] is False


def test_the_handler_is_named_the_way_vercel_expects(diag):
    """Vercel の Python ランタイムは `handler` を探す。"""

    from http.server import BaseHTTPRequestHandler

    assert issubclass(diag.handler, BaseHTTPRequestHandler)
    assert hasattr(diag.handler, "do_GET")
