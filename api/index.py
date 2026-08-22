"""Vercel サーバレス関数のエントリポイント。

`vercel.json` の rewrites で全パスをここへ流しているので、
ダッシュボードも API も1つの関数で受ける。

⚠ **`app` の束縛はトップレベルに置くこと。**

Vercel はビルド時にこのファイルを静的解析して、トップレベルの `app` を探す。
`try:` の中で import すると解析では見つからず、

    Found api/index.py but it does not define a top-level "app" FastAPI instance.

でビルドが落ちる。実行時には問題なく動くぶん気付きにくい。
一度これで本番が6回ぶん止まったので、`tests/test_entrypoint.py` で
「app がトップレベルで束縛されていること」を検査している。

起動時の失敗はここでは拾わない。`kanoyamgt.api.main` 側が
設定不足を案内画面に変えるので、握り潰す必要がない。
パッケージごと読み込めないような事態の切り分けは `api/debug.py` が担当する。
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"

# パッケージ本体は src/ にある。リポジトリのレイアウトのまま
# config/*.yaml を見つけさせるため、site-packages より優先させる。
# （requirements.txt 経由でも入るので、src/ がバンドルされなくても動く）
if SRC.is_dir() and str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from kanoyamgt.api.main import app  # noqa: E402

__all__ = ["app"]
