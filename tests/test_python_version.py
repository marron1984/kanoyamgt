"""実行環境の Python バージョンについての取り決め。

SQLAlchemy の `Mapped[str | None]` は注釈を実行時に評価するため、
Python 3.9 では import した瞬間に TypeError になる。
一方 pip はモジュールを import しないので **ビルドは成功してしまい**、
最初のリクエストで初めて落ちる。原因が非常に見えにくいので、
バージョンの指定が消えていないことをテストで押さえる。
"""

from __future__ import annotations

import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_pyproject_requires_a_modern_python():
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["requires-python"] == ">=3.11"


def test_the_hosting_python_version_is_pinned():
    """Vercel は Pipfile の python_version で実行時の Python を決める。"""

    pipfile = REPO_ROOT / "Pipfile"
    assert pipfile.is_file(), "Pipfile が無いと Vercel の Python が固定されない"

    text = pipfile.read_text(encoding="utf-8")
    assert 'python_version = "3.12"' in text


def test_no_lock_file_so_requirements_txt_stays_authoritative():
    """Pipfile.lock があると Vercel が依存をそちらから入れてしまう。"""

    assert not (REPO_ROOT / "Pipfile.lock").exists()


def test_the_dockerfile_uses_the_same_version():
    text = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "python:3.12" in text
