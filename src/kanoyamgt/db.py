"""DB エンジンとセッション。"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import NullPool, create_engine
from sqlalchemy.orm import Session, sessionmaker

from .config import DATA_DIR, get_settings
from .models import Base

logger = logging.getLogger(__name__)

_engine = None
_SessionLocal: sessionmaker[Session] | None = None


def get_engine():
    global _engine, _SessionLocal
    if _engine is None:
        url = get_settings().sqlalchemy_url
        if url.startswith("sqlite"):
            # 置き場所を用意する。読み取り専用のファイルシステム（サーバレス）では
            # 失敗するが、ここで落とすと理由の分からないクラッシュになる。
            # 実際に開けないことは接続時に SQLAlchemy 側のエラーとして出るので、
            # そちらに任せて先へ進める。
            path = url.split("sqlite:///")[-1]
            for directory in (DATA_DIR, Path(path).parent if path and path != ":memory:" else None):
                if directory is None:
                    continue
                try:
                    directory.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    logger.warning("%s を作成できませんでした: %s", directory, exc)
            _engine = create_engine(url, future=True, connect_args={"check_same_thread": False})
        else:
            # サーバレスでは実行環境が使い回されたり捨てられたりするので、
            # プロセス内でコネクションを抱え込まない。接続の多重化は
            # Neon / PgBouncer などプール付きの接続文字列側に任せる。
            serverless = bool(os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))
            _engine = create_engine(
                url,
                future=True,
                pool_pre_ping=True,
                poolclass=NullPool if serverless else None,
            )
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    return _engine


def init_db(force: bool = False) -> None:
    """テーブルを作成する（存在すれば何もしない）。

    サーバレスではコールドスタートのたびにテーブル確認が走ると往復が無駄なので、
    KANOYA_AUTO_MIGRATE=false で止められるようにしてある。
    その場合は日次バッチ側の `kanoya init` が用意する。
    """

    if not force and not get_settings().auto_migrate:
        return
    Base.metadata.create_all(get_engine())


@contextmanager
def session_scope() -> Iterator[Session]:
    get_engine()
    assert _SessionLocal is not None
    session = _SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_session() -> Iterator[Session]:
    """FastAPI の依存性注入用。"""

    with session_scope() as session:
        yield session
