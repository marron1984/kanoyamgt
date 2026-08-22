"""vercel.json の内容を固定する。

ここを1文字変えただけで Vercel のビルドが検証エラーになり、
本番が古いデプロイのまま止まる、という事故を起こしている。
ビルドが通ることを確認できている形から外れないよう、テストで縛る。

    2026-08-22: includeFiles を "{src,config}/**" から "**" に変えたところ、
    以降のデプロイが全て 1〜2 秒で Error になった。
    ビルドまで到達していないため Vercel 側のログにも手掛かりが少なく、
    本番は最後に成功したデプロイのまま6回ぶん取り残された。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
VERCEL_JSON = REPO_ROOT / "vercel.json"
FUNCTION_KEY = "api/index.py"


@pytest.fixture(scope="module")
def config() -> dict:
    return json.loads(VERCEL_JSON.read_text(encoding="utf-8"))


def test_it_is_valid_json(config):
    assert isinstance(config, dict)


def test_the_declared_function_actually_exists(config):
    assert FUNCTION_KEY in config["functions"]
    assert (REPO_ROOT / FUNCTION_KEY).is_file()


def test_include_files_is_not_a_bare_double_star(config):
    """"**" は Vercel に弾かれる。ビルドが 1〜2 秒で Error になる。"""

    include = config["functions"][FUNCTION_KEY]["includeFiles"]
    assert include.strip() != "**", "includeFiles に '**' を指定するとビルドが通らない"


def test_include_files_covers_the_config_directory(config):
    """config/*.yaml が関数に入らないと、施設設定を読めない。"""

    include = config["functions"][FUNCTION_KEY]["includeFiles"]
    assert "config" in include


def test_everything_is_routed_to_the_function(config):
    destinations = {r["destination"] for r in config["rewrites"]}
    assert destinations == {"/api/index"}


def test_security_headers_are_kept(config):
    keys = {h["key"] for entry in config["headers"] for h in entry["headers"]}
    assert {"X-Content-Type-Options", "X-Frame-Options", "Strict-Transport-Security"} <= keys


def test_requirements_installs_the_package_itself():
    """src/ が関数に入らなくても import できるようにしておく。"""

    lines = [
        line.strip()
        for line in (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert "." in lines
