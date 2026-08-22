"""Vercel サーバレス関数のエントリポイント。

Vercel の Python ランタイムは、このファイルが公開する ASGI アプリ `app` を呼ぶ。
`vercel.json` の rewrites で全パスをここへ流しているので、
ダッシュボードも API も1つの関数で受ける。

パッケージ本体は `src/kanoyamgt` にあるので import できるようにしてから読み込む。
（`requirements.txt` 経由でも入るが、リポジトリのレイアウトのまま
  `config/*.yaml` を見つけさせるため、こちらを優先させている）
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
if SRC.is_dir() and str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from kanoyamgt.api.main import app  # noqa: E402

__all__ = ["app"]
