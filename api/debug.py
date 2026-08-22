"""デプロイ診断用エンドポイント（/api/debug）。

アプリ本体が起動できないときでも、**確実に応答できる**ことだけを目的にしている。

* 標準ライブラリしか使わない（依存のインストールが失敗していても動く）
* Vercel の Python ランタイムで最も確実に認識される `handler` クラス形式
  （ASGI/WSGI の判定を通らないので、その判定が原因でも動く）
* 古い Python でも構文エラーにならない書き方

出すのは「何がどう見えているか」だけで、環境変数の値は出さない。
値らしき文字列がトレースに混ざっていた場合も伏せ字にしてから返す。
"""

import json
import os
import sys
import traceback
from http.server import BaseHTTPRequestHandler

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: 存在だけを報告する環境変数（値は絶対に出さない）
_WATCHED_ENV = (
    "KANOYA_DATABASE_URL",
    "POSTGRES_URL",
    "DATABASE_URL",
    "KANOYA_ACCESS_PASSWORD",
    "KANOYA_SECRET_KEY",
    "KANOYA_API_TOKEN",
    "KANOYA_AUTO_MIGRATE",
    "KANOYA_COLLECTORS",
    "KANOYA_RAKUTEN_APPLICATION_ID",
    "VERCEL",
    "VERCEL_ENV",
    "VERCEL_REGION",
)

_PACKAGES = (
    "fastapi",
    "starlette",
    "sqlalchemy",
    "pydantic",
    "pydantic_settings",
    "yaml",
    "jinja2",
    "itsdangerous",
    "multipart",
    "httpx",
    "psycopg",
)


def _scrub(text):
    """環境変数の値がトレースに混ざっていたら伏せる。"""

    for key, value in os.environ.items():
        if key.startswith(("KANOYA_", "POSTGRES", "DATABASE")) and len(value) > 6:
            text = text.replace(value, "***")
    return text


def _listdir(path):
    try:
        return sorted(os.listdir(path))[:60]
    except OSError as exc:
        return ["<読めません: %s>" % exc]


def _import_check(name):
    try:
        __import__(name)
        return "OK"
    except Exception as exc:  # noqa: BLE001
        return "NG: %s" % exc.__class__.__name__


def _app_import():
    src = os.path.join(REPO_ROOT, "src")
    if os.path.isdir(src) and src not in sys.path:
        sys.path.insert(0, src)
    try:
        from kanoyamgt.api.main import app  # noqa: F401

        return {"ok": True, "traceback": ""}
    except BaseException:  # noqa: BLE001 - 起動失敗の理由が知りたいので全部拾う
        return {"ok": False, "traceback": _scrub(traceback.format_exc())}


def collect():
    """診断結果を組み立てる。"""

    config_dir = os.path.join(REPO_ROOT, "config")
    return {
        "python": "%d.%d.%d" % sys.version_info[:3],
        "python_ok": sys.version_info >= (3, 11),
        "cwd": os.getcwd(),
        "repo_root": REPO_ROOT,
        "entry_file": os.path.abspath(__file__),
        "repo_root_files": _listdir(REPO_ROOT),
        "cwd_files": _listdir(os.getcwd()),
        "has_src_package": os.path.isdir(os.path.join(REPO_ROOT, "src", "kanoyamgt")),
        "has_config_dir": os.path.isdir(config_dir),
        "config_files": _listdir(config_dir) if os.path.isdir(config_dir) else [],
        "packages": dict((name, _import_check(name)) for name in _PACKAGES),
        "env_present": dict(
            (key, bool(os.environ.get(key))) for key in _WATCHED_ENV
        ),
        "app_import": _app_import(),
    }


class handler(BaseHTTPRequestHandler):  # noqa: N801 - Vercel が探す名前
    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler の規約
        try:
            payload = collect()
        except BaseException:  # noqa: BLE001
            payload = {"diagnostics_failed": _scrub(traceback.format_exc())}

        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
