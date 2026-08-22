"""Vercel サーバレス関数のエントリポイント。

Vercel の Python ランタイムは、このファイルが公開する ASGI アプリ `app` を呼ぶ。
`vercel.json` の rewrites で全パスをここへ流しているので、
ダッシュボードも API も1つの関数で受ける。

ここで一番大事なのは **起動に失敗したときに理由が分かること**。
アプリの import が失敗すると Vercel は FUNCTION_INVOCATION_FAILED としか出さず、
ログを見に行かないと何も分からない。そこで import を包んで、
失敗したときは原因を表示する最小のアプリに差し替える。

このファイルだけは古い Python でも構文エラーにならないように書いてある
（Vercel の Python バージョンが想定と違う場合、それ自体を画面に出したいため）。
"""

import os
import sys
import traceback

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO_ROOT, "src")

# パッケージ本体は src/ にある。リポジトリのレイアウトのまま
# config/*.yaml を見つけさせるため、site-packages より優先させる。
if os.path.isdir(SRC) and SRC not in sys.path:
    sys.path.insert(0, SRC)

_STARTUP_TRACEBACK = ""

try:
    from kanoyamgt.api.main import app
except BaseException:  # noqa: BLE001 - 起動失敗の理由を画面に出すために全部拾う
    _STARTUP_TRACEBACK = traceback.format_exc()
    app = None


def _bundle_report():
    """デプロイされた中身がどうなっているかを並べる。"""

    def exists(rel):
        return "OK" if os.path.exists(os.path.join(REPO_ROOT, rel)) else "見つからない"

    packages = []
    for name in ("fastapi", "sqlalchemy", "pydantic", "yaml", "jinja2", "itsdangerous", "psycopg"):
        try:
            __import__(name)
            packages.append(name + ": OK")
        except Exception:  # noqa: BLE001
            packages.append(name + ": 入っていない")

    version = "%d.%d.%d" % sys.version_info[:3]
    return [
        ("Python", version + ("（3.11 以上が必要）" if sys.version_info < (3, 11) else "")),
        ("関数の作業ディレクトリ", REPO_ROOT),
        ("src/kanoyamgt", exists("src/kanoyamgt")),
        ("config/property.yaml", exists("config/property.yaml")),
        ("config/pricing.yaml", exists("config/pricing.yaml")),
        ("依存パッケージ", " / ".join(packages)),
        ("KANOYA_DATABASE_URL", "設定済み" if os.environ.get("KANOYA_DATABASE_URL") else "未設定"),
        ("POSTGRES_URL", "設定済み" if os.environ.get("POSTGRES_URL") else "未設定"),
        ("DATABASE_URL", "設定済み" if os.environ.get("DATABASE_URL") else "未設定"),
        (
            "KANOYA_ACCESS_PASSWORD",
            "設定済み" if os.environ.get("KANOYA_ACCESS_PASSWORD") else "未設定",
        ),
    ]


def _failure_html():
    rows = "".join(
        "<tr><th>%s</th><td>%s</td></tr>" % (label, value) for label, value in _bundle_report()
    )
    hint = _hint()
    return """<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>起動できませんでした</title>
<style>
 body{font-family:"Hiragino Kaku Gothic ProN","Yu Gothic","Noto Sans JP",system-ui,sans-serif;
      background:#f6f5f2;color:#1d1d1b;margin:0;padding:24px;line-height:1.7;font-size:14px}
 main{max-width:760px;margin:0 auto;background:#fff;border:1px solid #e3ded6;border-radius:10px;padding:24px}
 h1{font-size:18px;margin:0 0 4px}
 .lead{color:#6f6a63;font-size:13px;margin:0 0 18px}
 .hint{background:#fbf3e8;border:1px solid #e6d6bf;border-radius:8px;padding:12px 14px;margin:0 0 18px}
 table{width:100%%;border-collapse:collapse;margin-bottom:18px;table-layout:fixed}
 th,td{padding:6px 8px;border-bottom:1px solid #eee;text-align:left;vertical-align:top;
       font-weight:400;word-break:break-all}
 th{color:#6f6a63;width:40%%}
 pre{background:#f4f2ee;border-radius:8px;padding:12px;overflow-x:auto;font-size:11px;
      line-height:1.5;white-space:pre-wrap;word-break:break-all}
</style></head>
<body><main>
<h1>アプリを起動できませんでした</h1>
<p class="lead">デプロイは成功していますが、関数の中でアプリの読み込みに失敗しています。</p>
<div class="hint">%s</div>
<table>%s</table>
<h2 style="font-size:14px">エラーの内容</h2>
<pre>%s</pre>
</main></body></html>""" % (hint, rows, _escape(_STARTUP_TRACEBACK))


def _hint():
    report = dict(_bundle_report())
    if sys.version_info < (3, 11):
        return (
            "<b>Python のバージョンが古い可能性があります。</b> "
            "Vercel のプロジェクト設定 → Settings → General → Python Version を "
            "3.12 に変更して再デプロイしてください。"
        )
    if report.get("src/kanoyamgt") != "OK" or report.get("config/property.yaml") != "OK":
        return (
            "<b>ソースまたは設定ファイルが関数に入っていません。</b> "
            "<code>vercel.json</code> の <code>includeFiles</code> が効いているか確認してください。"
        )
    if "入っていない" in report.get("依存パッケージ", ""):
        return (
            "<b>依存パッケージが入っていません。</b> "
            "<code>requirements.txt</code> がリポジトリ直下にあるか、"
            "ビルドログでインストールが成功しているか確認してください。"
        )
    return (
        "下の「エラーの内容」を確認してください。"
        "設定の入れ忘れであれば、Vercel の Environment Variables を直して再デプロイすれば直ります。"
        " より詳しい情報は <code>/api/debug</code> で確認できます。"
    )


def _escape(text):
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    )


class _FallbackApp:
    """起動に失敗したときだけ使う、原因を表示するだけの ASGI アプリ。

    **素の async 関数ではなくクラスにしてある**のが肝。
    Vercel の Python ランタイムは `app.__call__` がコルーチン関数かどうかで
    ASGI か WSGI かを判定する。モジュール直下の `async def` は
    `app.__call__` が method-wrapper になるため WSGI と誤判定され、
    せっかくの診断画面を出す前に関数ごとクラッシュする。
    """

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            message = await receive()
            while True:
                if message["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif message["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
                message = await receive()

        if scope["type"] != "http":
            return

        path = scope.get("path", "/")
        if path == "/api/health":
            body = b'{"status":"error","detail":"application failed to start"}'
            content_type = b"application/json"
        else:
            body = _failure_html().encode("utf-8")
            content_type = b"text/html; charset=utf-8"

        await send(
            {
                "type": "http.response.start",
                "status": 500,
                "headers": [
                    (b"content-type", content_type),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


_fallback_app = _FallbackApp()

if app is None:
    app = _fallback_app

__all__ = ["app"]
