"""サーバレスのエントリポイント。

Vercel はビルド時に `api/index.py` を静的解析して、トップレベルの `app` を探す。
見つからないとビルドが 1〜2 秒で落ちる（実行時には動くので気付きにくい）。

    2026-08-22: app の import を try/except の中に移したところ、
    「Found api/index.py but it does not define a top-level "app"
    FastAPI instance.」でビルドが落ち、本番が6回ぶん古いまま止まった。

同じことを二度やらないよう、構文レベルで検査する。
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
    """Vercel の静的解析が見つけられる位置に app があること。"""

    assert any(_binds_app(node) for node in tree.body), (
        "api/index.py のトップレベルに app の束縛が無い。"
        "Vercel のビルドが「does not define a top-level app」で落ちる。"
    )


def test_app_is_not_hidden_inside_a_try_or_condition(tree):
    """try / if の中に隠すと静的解析から見えなくなる。"""

    for node in ast.walk(tree):
        if isinstance(node, (ast.Try, ast.If, ast.FunctionDef, ast.AsyncFunctionDef)):
            for child in ast.walk(node):
                if child is not node and _binds_app(child):
                    raise AssertionError(
                        f"app の束縛が {type(node).__name__} の中にある "
                        f"({ENTRYPOINT.name}:{getattr(child, 'lineno', '?')})。"
                        "トップレベルに出すこと。"
                    )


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
