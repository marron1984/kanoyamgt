"""サーバレスのエントリポイント。

Vercel はビルド時に `api/index.py` を静的解析して、トップレベルの `app` を探す。
見つからないとビルドが 1〜2 秒で落ちる（実行時には動くので気付きにくい）。

    2026-08-22: app の import を try/except の中に移したところ、
    「Found api/index.py but it does not define a top-level "app"
    FastAPI instance.」でビルドが落ち、本番が6回ぶん古いまま止まった。

いまは「先に空の FastAPI を代入してから本体を読み込む」形にして、
静的解析にも見つかり、読み込みに失敗しても理由を返せるようにしてある。
その構造を構文レベルで検査する。
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINT = REPO_ROOT / "api" / "index.py"


@pytest.fixture(scope="module")
def entrypoint():
    sys.path.insert(0, str(REPO_ROOT / "api"))
    import index

    yield index
    sys.path.remove(str(REPO_ROOT / "api"))


@pytest.fixture(scope="module")
def tree() -> ast.Module:
    return ast.parse(ENTRYPOINT.read_text(encoding="utf-8"))


def _binds_app(node: ast.AST) -> bool:
    if isinstance(node, ast.ImportFrom):
        return any((alias.asname or alias.name) == "app" for alias in node.names)
    if isinstance(node, ast.Assign):
        return any(isinstance(t, ast.Name) and t.id == "app" for t in node.targets)
    return False


def test_app_is_bound_at_the_top_level(tree):
    """Vercel の静的解析が見つけられる位置に app があること。

    ここが崩れるとビルドが通らず、本番が古いデプロイのまま止まる。
    """

    assert any(_binds_app(node) for node in tree.body), (
        "api/index.py のトップレベルに app の束縛が無い。"
        "Vercel のビルドが「does not define a top-level app」で落ちる。"
    )


def test_the_top_level_binding_is_a_fastapi_instance(tree):
    """静的解析は FastAPI のインスタンスを探している。"""

    for node in tree.body:
        if isinstance(node, ast.Assign) and _binds_app(node):
            assert isinstance(node.value, ast.Call)
            assert getattr(node.value.func, "id", "") == "FastAPI"
            return
    pytest.fail("トップレベルに app = FastAPI(...) が無い")


def test_it_exposes_a_fastapi_app(entrypoint):
    from fastapi import FastAPI

    assert isinstance(entrypoint.app, FastAPI)


def test_the_app_is_recognised_as_an_asgi_app(entrypoint):
    """Vercel は app.__call__ がコルーチン関数かで ASGI/WSGI を判定する。"""

    import inspect

    assert inspect.iscoroutinefunction(entrypoint.app.__call__)


def test_no_handler_is_exposed(entrypoint):
    """Vercel は handler があれば ASGI より優先して使ってしまう。

    診断は別の関数（api/debug.py）が担当するので、ここには置かない。
    """

    assert not hasattr(entrypoint, "handler")


def test_the_real_app_replaces_the_placeholder(entrypoint):
    """本体を読み込めたら、空の FastAPI ではなく本物が公開されること。"""

    assert entrypoint._STARTUP_TRACEBACK == ""
    assert entrypoint.app.title == "鹿のや ダイレクトプライシング"


def test_the_failure_text_names_the_environment(entrypoint):
    text = entrypoint._failure_text()
    assert "アプリを起動できませんでした" in text
    assert "Python" in text
    assert "/api/debug" in text


def test_the_failure_text_hides_secret_values(entrypoint, monkeypatch):
    monkeypatch.setenv("KANOYA_DATABASE_URL", "postgres://user:hunter2secret@host/db")
    monkeypatch.setattr(
        entrypoint, "_STARTUP_TRACEBACK", "could not connect to postgres://user:hunter2secret@host/db"
    )
    text = entrypoint._failure_text()
    assert "hunter2secret" not in text
    assert "***" in text


def test_an_old_python_is_called_out(entrypoint, monkeypatch):
    monkeypatch.setattr(entrypoint.sys, "version_info", (3, 9, 0))
    monkeypatch.setattr(entrypoint, "_STARTUP_TRACEBACK", "TypeError: unsupported operand")
    assert "3.12" in entrypoint._failure_text()
