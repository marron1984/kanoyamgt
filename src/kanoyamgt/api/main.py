"""FastAPI アプリ本体。"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from ..config import get_property, get_settings, reload_configs
from ..db import init_db
from .routes.prices import router as prices_router

logger = logging.getLogger(__name__)

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))

@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    init_db()
    logger.info("起動しました: %s", get_property().name)
    yield


app = FastAPI(
    title="鹿のや ダイレクトプライシング",
    description="周辺宿泊施設のレート調査と、日次の推奨価格提示・承認・反映",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(prices_router)
app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")


@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request) -> HTMLResponse:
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
        },
    )


@app.post("/api/reload-config")
def reload_config() -> dict:
    """config/*.yaml を編集したあとに、再起動せず読み直す。"""

    reload_configs()
    from ..pricing.calendar import clear_cache

    clear_cache()
    return {"status": "reloaded"}
