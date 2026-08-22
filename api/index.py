"""Vercel サーバレス関数のエントリポイント。

`vercel.json` の rewrites で全パスをここへ流しているので、
ダッシュボードも API も1つの関数で受ける。

⚠ **`app` はトップレベルで束縛すること。**

Vercel はビルド時にこのファイルを静的解析して、トップレベルの `app` を探す。
`try:` の中だけで束縛すると解析では見つからず、

    Found api/index.py but it does not define a top-level "app" FastAPI instance.

でビルドが落ちる。実行時には動くぶん気付きにくい。
そこで **先に空の FastAPI を代入してから**、本体の読み込みを試す。
こうすると静的解析にも見つかり、読み込みに失敗しても
Vercel の「crashed」ではなく理由を書いた画面を返せる。

`tests/test_entrypoint.py` がこの構造を構文レベルで検査している。
"""

from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import PlainTextResponse

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"

# パッケージ本体は src/ にある。リポジトリのレイアウトのまま
# config/*.yaml を見つけさせるため、site-packages より優先させる。
# （requirements.txt 経由でも入るので、src/ がバンドルされなくても動く）
if SRC.is_dir() and str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

#: 静的解析に見つけてもらうためのトップレベル束縛。
#: 本体を読み込めた場合は、この下で本物に差し替わる。
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

_STARTUP_TRACEBACK = ""


def _scrub(text: str) -> str:
    """環境変数の値がトレースに混ざっていたら伏せる。"""

    for key, value in os.environ.items():
        if key.startswith(("KANOYA_", "POSTGRES", "DATABASE")) and len(value) > 6:
            text = text.replace(value, "***")
    return text


def _failure_text() -> str:
    version = "%d.%d.%d" % sys.version_info[:3]
    hint = ""
    if sys.version_info < (3, 11):
        hint = (
            "\n★ Python が古すぎます（3.11 以上が必要）。\n"
            "  Vercel のプロジェクト設定で Python のバージョンを 3.12 にしてください。\n"
        )
    elif not (SRC / "kanoyamgt").is_dir() and "kanoyamgt" in _STARTUP_TRACEBACK:
        hint = "\n★ パッケージが見つかりません。requirements.txt のインストールを確認してください。\n"

    return (
        "アプリを起動できませんでした\n"
        "================================\n"
        f"Python      : {version}\n"
        f"作業ディレクトリ: {REPO_ROOT}\n"
        f"src/kanoyamgt : {'あり' if (SRC / 'kanoyamgt').is_dir() else 'なし'}\n"
        f"config/       : {'あり' if (REPO_ROOT / 'config').is_dir() else 'なし'}\n"
        f"{hint}\n"
        "エラーの内容\n"
        "----------------\n"
        f"{_scrub(_STARTUP_TRACEBACK)}\n"
        "詳しい情報は /api/debug で確認できます。\n"
    )


try:
    from kanoyamgt.api.main import app as _loaded_app
except BaseException:  # 起動失敗の理由を画面に出すために全部拾う
    _STARTUP_TRACEBACK = traceback.format_exc()

    @app.get("/api/health")
    def _health() -> dict:
        return {"status": "error", "detail": "application failed to start"}

    @app.get("/{full_path:path}")
    def _diagnose(full_path: str) -> PlainTextResponse:
        return PlainTextResponse(_failure_text(), status_code=500)

else:
    app = _loaded_app

__all__ = ["app"]
