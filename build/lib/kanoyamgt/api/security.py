"""ネットに出す以上、最低限の鍵はかける。

このダッシュボードには「価格を承認して各OTAに配信する」ボタンがある。
URL を知られただけで誰でも押せる状態で公開するわけにはいかない。

2通りの入り口を用意している。

* **人**  … 共有パスワードでログインし、署名付きセッション Cookie を持つ
* **機械** … `Authorization: Bearer <KANOYA_API_TOKEN>` で日次ジョブを叩く
             （GitHub Actions の cron がこれを使う）

`KANOYA_ACCESS_PASSWORD` が未設定のときは **外部からのアクセスを全て拒否** する。
「設定を忘れたまま公開してしまい、誰でも入れる」という事故を起こさないため、
開けっ放しではなく閉じる側に倒してある。手元での開発だけは通す。
"""

from __future__ import annotations

import hmac
import logging
import time
from dataclasses import dataclass

from fastapi import HTTPException, Request, status

from ..clock import now_local
from ..config import get_settings

logger = logging.getLogger(__name__)

SESSION_KEY = "kanoya_operator"

#: 手元での開発・テスト用に素通しするクライアント
_LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}

#: ログイン失敗の総当たり対策（プロセス内のみ。多重起動時は各プロセスで独立）
_MAX_ATTEMPTS = 5
_LOCKOUT_SECONDS = 300
_attempts: dict[str, tuple[int, float]] = {}


class NotAuthenticated(Exception):
    """ログインしていない（HTML ならログイン画面へ誘導する）。"""


@dataclass(frozen=True)
class Principal:
    """誰としてアクセスしているか。"""

    kind: str  # operator / api / local
    label: str

    @property
    def is_machine(self) -> bool:
        return self.kind == "api"


def _client_host(request: Request) -> str:
    return request.client.host if request.client else ""


def _is_local(request: Request) -> bool:
    return _client_host(request) in _LOCAL_HOSTS


def _bearer_token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    return value.strip() if scheme.lower() == "bearer" else ""


def require_operator(request: Request) -> Principal:
    """すべての保護対象ルートで使う依存性。"""

    settings = get_settings()

    token = _bearer_token(request)
    if token:
        if settings.api_token and hmac.compare_digest(token, settings.api_token):
            return Principal("api", "APIトークン")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="APIトークンが違います")

    if request.session.get(SESSION_KEY):
        return Principal("operator", str(request.session.get("label") or "運用担当"))

    if not settings.access_password:
        if _is_local(request):
            return Principal("local", "ローカル接続")
        logger.error(
            "KANOYA_ACCESS_PASSWORD が未設定のため %s からのアクセスを拒否しました",
            _client_host(request),
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "KANOYA_ACCESS_PASSWORD が未設定です。"
                "ネットに公開する場合は必ずパスワードを設定してください。"
            ),
        )

    raise NotAuthenticated


# ----------------------------------------------------------------------
def locked_out(request: Request) -> int:
    """ロックアウト中なら残り秒数を返す。"""

    count, until = _attempts.get(_client_host(request), (0, 0.0))
    remaining = int(until - time.monotonic())
    return remaining if count >= _MAX_ATTEMPTS and remaining > 0 else 0


def attempt_login(request: Request, password: str) -> bool:
    """パスワードを検証し、成功したらセッションを張る。"""

    settings = get_settings()
    host = _client_host(request)

    if not settings.access_password:
        return False

    if hmac.compare_digest(password, settings.access_password):
        _attempts.pop(host, None)
        request.session[SESSION_KEY] = True
        request.session["label"] = "運用担当"
        request.session["since"] = now_local().isoformat()
        return True

    count, _ = _attempts.get(host, (0, 0.0))
    _attempts[host] = (count + 1, time.monotonic() + _LOCKOUT_SECONDS)
    logger.warning("ログイン失敗 (%s) %d回目", host, count + 1)
    return False


def logout(request: Request) -> None:
    request.session.clear()


def auth_status(request: Request) -> dict:
    """画面表示用のログイン状態。"""

    settings = get_settings()
    return {
        "logged_in": bool(request.session.get(SESSION_KEY)),
        "password_configured": bool(settings.access_password),
        "api_token_configured": bool(settings.api_token),
    }
