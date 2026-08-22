"""FastAPI アプリ本体。

ホスティング上で単体で立ち上がることを前提にしている。

ここで一番気をつけているのは、**設定が足りないときに黙って落ちない**ことだ。
サーバレスでは例外がそのまま関数のクラッシュになり、
利用者側には「FUNCTION_INVOCATION_FAILED」としか出ない。
それでは何を直せばいいのか分からないので、起動時の失敗は握って
「何が足りないか」を書いた画面を返す。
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
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.sessions import SessionMiddleware

from .. import BUILD_MARKER, __version__
from ..config import CONFIG_DIR, DEFAULT_SQLITE_URL, get_property, get_settings, reload_configs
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

#: 日本語を含む JSON を返すときの Content-Type。
#: charset を書かないと、ブラウザが別の文字コードと推測して文字化けする。
JSON_UTF8 = "application/json; charset=utf-8"

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))

#: 起動時に見つかった致命的な設定の不足。空なら正常。
_STARTUP_ERROR: dict[str, str] = {}


def startup_error() -> dict[str, str]:
    return dict(_STARTUP_ERROR)


def _check_database() -> dict[str, str] | None:
    """使えるデータベースが指定されているか。

    サーバレスにはディスクが無い。既定の SQLite のまま公開すると、
    書き込めない場所を開こうとして意味の分からない例外で落ちる。
    それより先に、設定が足りないことを名指しで伝える。
    """

    import os

    from ..config import DEFAULT_SQLITE_URL

    settings = get_settings()
    serverless = bool(os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))
    if serverless and settings.database_url == DEFAULT_SQLITE_URL:
        return {
            "title": "データベースが設定されていません",
            "detail": (
                "サーバレス環境にはディスクが無いため、既定の SQLite は使えません。"
                "PostgreSQL（Neon など）を用意して接続してください。"
            ),
            "action": (
                "Vercel の Storage から Neon を作成してこのプロジェクトに接続するか、"
                "環境変数 KANOYA_DATABASE_URL に接続文字列を設定して再デプロイしてください。"
            ),
        }
    return None


def _prepare() -> object:
    """起動時の準備。失敗しても例外は投げず、_STARTUP_ERROR に理由を残す。"""

    settings = get_settings()

    if not CONFIG_DIR.is_dir():
        _STARTUP_ERROR.update(
            {
                "title": "設定ファイルが見つかりません",
                "detail": f"{CONFIG_DIR} がデプロイに含まれていません。",
                "action": "vercel.json の includeFiles を確認して再デプロイしてください。",
            }
        )
        return None

    db_problem = _check_database()
    if db_problem:
        _STARTUP_ERROR.update(db_problem)
        return None

    # テーブル作成と競合マスタの同期。
    # サーバレスではコールドスタートのたびに走らせる意味が無いので、
    # KANOYA_AUTO_MIGRATE=false のときは日次バッチ（kanoya init）に任せる。
    if settings.auto_migrate:
        try:
            init_db()
            with session_scope() as session:
                count = sync_competitors(session)
        except SQLAlchemyError as exc:
            logger.exception("データベースを準備できませんでした")
            _STARTUP_ERROR.update(
                {
                    "title": "データベースに接続できません",
                    "detail": str(exc.__cause__ or exc)[:400],
                    "action": (
                        "接続文字列（KANOYA_DATABASE_URL / POSTGRES_URL）を確認してください。"
                        "Neon の場合は末尾に ?sslmode=require が必要です。"
                    ),
                }
            )
            return None
        logger.info("起動しました: %s / 競合 %d件", get_property().name, count)
    else:
        logger.info("KANOYA_AUTO_MIGRATE=false のため、起動時のテーブル作成は行いません")

    if not settings.access_password:
        logger.warning(
            "KANOYA_ACCESS_PASSWORD が未設定です。ローカル以外からのアクセスは全て拒否されます。"
        )

    if not settings.enable_scheduler:
        return None

    # プロセスが常駐するホスティングでのみ有効。
    # サーバレスのようにプロセスが残らない環境では GitHub Actions 側の cron を使う。
    from apscheduler.schedulers.background import BackgroundScheduler

    from ..jobs.scheduler import configure

    scheduler = BackgroundScheduler(timezone=settings.timezone)
    configure(scheduler)
    scheduler.start()
    logger.info("アプリ内スケジューラを開始しました")
    return scheduler


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """起動処理。**ここから例外を出さない**。

    サーバレスでは lifespan で例外が出るとアプリが起動できず、
    利用者には FUNCTION_INVOCATION_FAILED としか出ない。
    想定できていない失敗（設定ファイルの破損、DBドライバの欠落など）も
    まとめて拾って、案内画面に変えられる形で残す。
    """

    _STARTUP_ERROR.clear()
    scheduler = None

    try:
        scheduler = _prepare()
    except BaseException as exc:
        logger.exception("起動処理に失敗しました")
        _STARTUP_ERROR.update(
            {
                "title": "起動処理に失敗しました",
                "detail": f"{type(exc).__name__}: {exc}"[:400],
                "action": (
                    "設定ファイルと環境変数を確認してください。"
                    "詳しい情報は /api/debug で確認できます。"
                ),
            }
        )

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

_STATIC_DIR = WEB_DIR / "static"
if _STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")
else:  # pragma: no cover - デプロイの取りこぼしを黙って通さない
    logger.error("静的ファイルが見つかりません: %s", _STATIC_DIR)


# ---- 設定不足のときの案内 ---------------------------------------------
def _setup_response(request: Request, problem: dict[str, str], status: int = 503) -> object:
    if request.url.path.startswith("/api/"):
        return JSONResponse(
            {"detail": problem["title"], "action": problem.get("action", "")},
            status_code=status,
            media_type=JSON_UTF8,
        )
    return templates.TemplateResponse(
        request,
        "setup.html",
        {"problem": problem, "build": BUILD_MARKER},
        status_code=status,
    )


@app.middleware("http")
async def _guard_setup(request: Request, call_next: object) -> object:
    """設定が足りていないときは、案内画面を返す。

    そのまま通すと、テーブルが無い / 接続できないという例外が
    そこら中から出て、利用者には 500 としか見えなくなる。
    """

    path = request.url.path
    # 静的ファイルは案内画面を読ませるために通す。
    # ヘルスチェックは自前で「異常」を名乗るので、こちらでは触らない。
    # 診断と死活監視は、設定が足りていないときこそ答えられる必要がある
    if (
        _STARTUP_ERROR
        and path not in ("/api/health", "/api/debug")
        and not path.startswith("/static/")
    ):
        return _setup_response(request, _STARTUP_ERROR)

    try:
        return await call_next(request)  # type: ignore[operator]
    except SQLAlchemyError as exc:
        # よくあるのは「テーブルがまだ無い」。初回セットアップの取りこぼしなので名指しで伝える。
        logger.exception("データベース操作に失敗しました")
        return _setup_response(
            request,
            {
                "title": "データベースの準備ができていません",
                "detail": str(exc.__cause__ or exc)[:400],
                "action": (
                    "GitHub の Actions タブから「日次プライシング」を1回手動実行してください。"
                    "その中の `kanoya init` がテーブルを作ります。"
                ),
            },
        )


@app.exception_handler(NotAuthenticated)
async def _not_authenticated(request: Request, _exc: NotAuthenticated) -> object:
    """API には 401 を返し、画面からのアクセスはログインへ送る。"""

    if request.url.path.startswith("/api/"):
        return JSONResponse(
        {"detail": "ログインが必要です"}, status_code=401, media_type=JSON_UTF8
    )
    return RedirectResponse(f"/login?next={request.url.path}", status_code=303)


# ---- 公開ルート -------------------------------------------------------
@app.get("/api/health")
def health() -> JSONResponse:
    """死活監視用。ホスティングのヘルスチェックが叩くので認証は掛けない。"""

    if _STARTUP_ERROR:
        return JSONResponse(
            {"status": "error", "detail": _STARTUP_ERROR["title"], "build": BUILD_MARKER},
            status_code=503,
            media_type=JSON_UTF8,
        )
    return JSONResponse(
        {"status": "ok", "version": __version__, "build": BUILD_MARKER}, media_type=JSON_UTF8
    )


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
            "build": BUILD_MARKER,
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

    return RedirectResponse(f"/login?next={next}&error=パスワードが違います", status_code=303)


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


@app.get("/api/debug")
def debug_report(request: Request) -> JSONResponse:
    """デプロイ診断。

    `vercel.json` の rewrites で全パスがこの関数に流れるため、
    独立した関数として置いた `api/debug.py` にはそのままでは届かない。
    同じ内容をアプリ側からも返せるようにしておく。

    出すのは「何がどう見えているか」だけで、環境変数の値は出さない。
    """

    import os
    import sys

    settings = get_settings()
    watched = (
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
    )
    return JSONResponse(
        {
            "build": BUILD_MARKER,
            "version": __version__,
            "python": "{}.{}.{}".format(*sys.version_info[:3]),
            "config_dir": str(CONFIG_DIR),
            "config_found": CONFIG_DIR.is_dir(),
            "database": {
                "configured": settings.database_url != DEFAULT_SQLITE_URL,
                "driver": settings.sqlalchemy_url.split("://")[0],
            },
            "collectors": settings.collector_names,
            "connector": settings.connector,
            "auto_migrate": settings.auto_migrate,
            "startup_error": startup_error(),
            "env_present": {key: bool(os.environ.get(key)) for key in watched},
        },
        media_type=JSON_UTF8,
    )


@app.post("/api/reload-config")
def reload_config(_: Principal = Depends(require_operator)) -> dict:
    """config/*.yaml を編集したあとに、再起動せず読み直す。"""

    reload_configs()
    from ..pricing.calendar import clear_cache

    clear_cache()
    return {"status": "reloaded"}
