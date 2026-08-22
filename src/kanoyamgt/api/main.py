"""FastAPI アプリ本体。

ホスティング上で単体で立ち上がることを前提にしている。
起動時に DB を用意し、競合マスタを YAML から同期するので、
デプロイ直後に人がコンソールから初期化コマンドを打つ必要はない。
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from ..config import get_property, get_settings, reload_configs
from ..db import init_db, session_scope
from ..services.ingest import sync_competitors
from .routes.prices import router as prices_router
from .security import (
    NotAuthenticated,
    Principal,
    attempt_login,
    locked_out,
    logout,
    require_operator,
)

logger = logging.getLogger(__name__)

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()

    # デプロイ直後でも動くよう、テーブル作成と競合マスタの同期はここで済ませる
    init_db()
    with session_scope() as session:
        count = sync_competitors(session)
    logger.info("起動しました: %s / 競合 %d件", get_property().name, count)

    if not settings.access_password:
        logger.warning(
            "KANOYA_ACCESS_PASSWORD が未設定です。"
            "ローカル以外からのアクセスは全て拒否されます。"
        )

    scheduler = None
    if settings.enable_scheduler:
        # プロセスが常駐するホスティングでのみ有効。
        # 無料枠のようにアイドルで停止する環境では GitHub Actions 側の cron を使う。
        from apscheduler.schedulers.background import BackgroundScheduler

        from ..jobs.scheduler import configure

        scheduler = BackgroundScheduler(timezone=settings.timezone)
        configure(scheduler)
        scheduler.start()
        logger.info("アプリ内スケジューラを開始しました")

    yield

    if scheduler is not None:
        scheduler.shutdown(wait=False)


app = FastAPI(
    title="鹿のや ダイレクトプライシング",
    description="周辺宿泊施設のレート調査と、日次の推奨価格提示・承認・反映",
    version="0.1.0",
    lifespan=lifespan,
    # 認証前に叩ける面を減らすため、対話ドキュメントは既定で閉じる
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

_settings = get_settings()
app.add_middleware(
    SessionMiddleware,
    secret_key=_settings.session_secret,
    max_age=_settings.session_max_age,
    same_site="lax",
    https_only=_settings.public_base_url.startswith("https://"),
)

app.include_router(prices_router, dependencies=[Depends(require_operator)])
app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")


@app.exception_handler(NotAuthenticated)
async def _not_authenticated(request: Request, _exc: NotAuthenticated) -> object:
    """API には 401 を返し、画面からのアクセスはログインへ送る。"""

    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "ログインが必要です"}, status_code=401)
    return RedirectResponse(f"/login?next={request.url.path}", status_code=303)


# ---- 公開ルート -------------------------------------------------------
@app.get("/api/health")
def health() -> dict:
    """死活監視用。ホスティングのヘルスチェックが叩くので認証は掛けない。"""

    return {"status": "ok"}


@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request, next: str = "/", error: str | None = None) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "login.html",
        {
            "property": get_property(),
            "next": next,
            "error": error,
            "password_configured": bool(get_settings().access_password),
        },
    )


@app.post("/login")
def login_submit(
    request: Request, password: str = Form(...), next: str = Form("/")
) -> RedirectResponse:
    remaining = locked_out(request)
    if remaining:
        return RedirectResponse(
            f"/login?next={next}&error=" + f"試行回数が上限に達しました。{remaining}秒後に再度お試しください。",
            status_code=303,
        )

    if attempt_login(request, password):
        return RedirectResponse(next or "/", status_code=303)

    return RedirectResponse(
        f"/login?next={next}&error=パスワードが違います", status_code=303
    )


@app.get("/logout")
def logout_route(request: Request) -> RedirectResponse:
    logout(request)
    return RedirectResponse("/login", status_code=303)


# ---- 保護ルート -------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def dashboard(
    request: Request, principal: Principal = Depends(require_operator)
) -> HTMLResponse:
    prop = get_property()
    settings = get_settings()
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            "property": prop,
            "rooms": prop.rooms,
            "rooms_json": json.dumps([asdict(r) for r in prop.rooms], ensure_ascii=False),
            "connector": settings.connector,
            "auto_publish": settings.auto_publish,
            "principal": principal,
            "can_logout": principal.kind == "operator",
        },
    )


@app.post("/api/reload-config")
def reload_config(_: Principal = Depends(require_operator)) -> dict:
    """config/*.yaml を編集したあとに、再起動せず読み直す。"""

    reload_configs()
    from ..pricing.calendar import clear_cache

    clear_cache()
    return {"status": "reloaded"}
