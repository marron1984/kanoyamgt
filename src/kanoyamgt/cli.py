"""コマンドライン。日次バッチも運用時の手作業もここから叩く。

    kanoya init                 # DB 初期化
    kanoya daily                # 収集 → 推奨（毎朝これを cron で回す）
    kanoya collect --days 120   # 競合レート収集のみ
    kanoya recommend            # 推奨価格の再計算のみ
    kanoya show --days 21       # 推奨一覧を確認
    kanoya approve --days 14 --max-change 0.05
    kanoya publish              # 承認済みを反映（既定は CSV 出力）
    kanoya serve                # ダッシュボードを起動
"""

from __future__ import annotations

import json
import logging
from datetime import date, timedelta

import typer

from .clock import today as business_today
from .config import get_property, get_settings
from .db import init_db, session_scope
from .services import ingest
from .services import inventory as inventory_svc
from .services import publish as publish_svc
from .services import recommend as recommend_svc

app = typer.Typer(help="奈良春日 鹿のや ダイレクトプライシング", no_args_is_help=True)
competitors_app = typer.Typer(help="競合マスタの操作")
app.add_typer(competitors_app, name="competitors")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def _echo_json(data: dict) -> None:
    typer.echo(json.dumps(data, ensure_ascii=False, indent=2))


@app.command()
def init() -> None:
    """テーブルを作成し、競合マスタを YAML から同期する。"""

    init_db(force=True)
    with session_scope() as session:
        count = ingest.sync_competitors(session)
    prop = get_property()
    typer.echo(f"初期化しました: {prop.name} / 客室 {prop.total_rooms}室 / 競合 {count}件")


@app.command()
def collect(
    days: int = typer.Option(None, help="何日先まで調査するか"),
    as_of: str = typer.Option(None, help="調査日 (YYYY-MM-DD)。既定は今日"),
    date_from: str = typer.Option(None, "--from", help="この宿泊日から調査する（部分更新用）"),
    collectors: str = typer.Option(None, help="使用するコレクター（カンマ区切り）"),
    budget: float = typer.Option(None, help="この秒数を目安に打ち切る（0=無制限）"),
) -> None:
    """競合の販売価格を収集して市場指標を更新する。"""

    init_db(force=True)
    names = [c.strip() for c in collectors.split(",")] if collectors else None
    with session_scope() as session:
        summary = ingest.collect_rates(
            session,
            as_of=date.fromisoformat(as_of) if as_of else None,
            horizon_days=days,
            collector_names=names,
            date_from=date.fromisoformat(date_from) if date_from else None,
            budget_seconds=budget,
        )
    _echo_json(summary)


@app.command()
def recommend(
    days: int = typer.Option(None, help="何日先まで計算するか"),
    as_of: str = typer.Option(None, help="基準日 (YYYY-MM-DD)"),
) -> None:
    """推奨価格を計算する。"""

    init_db(force=True)
    with session_scope() as session:
        summary = recommend_svc.generate(
            session,
            as_of=date.fromisoformat(as_of) if as_of else None,
            horizon_days=days,
        )
    _echo_json(summary)


@app.command()
def daily(
    days: int = typer.Option(None, help="何日先まで対象にするか"),
    publish_after: bool = typer.Option(False, "--publish", help="計算後にそのまま反映する"),
) -> None:
    """毎朝の定常運転: 収集 → 推奨（必要なら反映まで）。"""

    init_db(force=True)
    with session_scope() as session:
        collected = ingest.collect_rates(session, horizon_days=days)
        computed = recommend_svc.generate(session, horizon_days=days)
        result = {"collect": collected, "recommend": computed}
        if publish_after:
            result["publish"] = publish_svc.publish(session)
    _echo_json(result)


@app.command()
def show(
    days: int = typer.Option(21, help="表示日数"),
    room: str = typer.Option(None, help="客室コードで絞り込む"),
    status: str = typer.Option(None, help="ステータスで絞り込む (pending/approved/...)"),
) -> None:
    """推奨価格を一覧表示する。"""

    init_db(force=True)
    today = business_today()
    prop = get_property()
    with session_scope() as session:
        rows = recommend_svc.latest_recommendations(session, today, today + timedelta(days=days), room)
        if status:
            rows = [r for r in rows if r.status == status]

        typer.echo(f"{'宿泊日':<12}{'客室':<18}{'現在':>10}{'推奨':>10}{'差':>8}  状態")
        typer.echo("-" * 76)
        for r in rows:
            name = prop.room(r.room_code).name
            current = f"{r.current_price:,.0f}" if r.current_price else "-"
            delta = f"{r.delta_pct:+.1%}" if r.delta_pct is not None else "-"
            typer.echo(
                f"{r.stay_date:%Y-%m-%d}  {name:<16}{current:>10}{r.recommended_price:>10,.0f}"
                f"{delta:>8}  {r.status}"
            )


@app.command()
def approve(
    days: int = typer.Option(14, help="対象日数"),
    max_change: float = typer.Option(
        None, help="この変動率以下の提案だけ承認する（例: 0.05）"
    ),
    actor: str = typer.Option("operator", help="操作者名"),
) -> None:
    """pending の推奨をまとめて承認する。"""

    init_db(force=True)
    today = business_today()
    with session_scope() as session:
        count = recommend_svc.approve_bulk(
            session, today, today + timedelta(days=days), actor=actor, max_change=max_change
        )
    typer.echo(f"{count}件を承認しました")


@app.command()
def publish(
    days: int = typer.Option(None, help="対象日数"),
    connector: str = typer.Option(None, help="csv / dryrun / http"),
) -> None:
    """承認済みの価格を反映する。"""

    init_db(force=True)
    today = business_today()
    horizon = days if days is not None else get_settings().horizon_days
    with session_scope() as session:
        summary = publish_svc.publish(
            session,
            date_from=today,
            date_to=today + timedelta(days=horizon),
            connector_name=connector,
        )
    _echo_json(summary)


@app.command()
def import_inventory(path: str = typer.Argument(None, help="在庫CSVのパス")) -> None:
    """PMS から出した在庫CSVを取り込む。"""

    from pathlib import Path

    init_db(force=True)
    with session_scope() as session:
        count = inventory_svc.import_inventory_csv(session, Path(path) if path else None)
    typer.echo(f"{count}件の在庫を取り込みました")


@app.command()
def demo(days: int = typer.Option(60, help="何日ぶんのデモデータを作るか")) -> None:
    """サンプルデータ一式を作る（オフラインで挙動を確認するため）。"""

    init_db(force=True)
    today = business_today()
    stay_dates = ingest.date_range(today, days)
    with session_scope() as session:
        ingest.sync_competitors(session)
        inventory_svc.seed_demo_inventory(session, stay_dates)
        collected = ingest.collect_rates(session, horizon_days=days, collector_names=["sample"])
        computed = recommend_svc.generate(session, horizon_days=days)
    _echo_json({"collect": collected, "recommend": computed})
    typer.echo("`kanoya serve` でダッシュボードを開いてください。")


@competitors_app.command("resolve")
def competitors_resolve(keyword: str = typer.Argument(..., help="施設名")) -> None:
    """施設名から楽天トラベルのホテル番号を検索する。"""

    from .collectors.rakuten import RakutenCollector

    collector = RakutenCollector()
    ok, reason = collector.available()
    if not ok:
        typer.secho(reason, fg=typer.colors.RED)
        raise typer.Exit(1)
    for hit in collector.resolve_hotel_no(keyword):
        typer.echo(f"{hit['hotel_no']}\t{hit['name']}\t{hit['address']}")


@competitors_app.command("list")
def competitors_list() -> None:
    """登録済みの競合を表示する。"""

    from .config import get_competitors

    for comp in get_competitors():
        mark = comp.rakuten_hotel_no or "(番号未設定)"
        typer.echo(f"{comp.code:<20}{comp.tier:<10}w={comp.weight:<5}{mark:<14}{comp.name}")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="待ち受けホスト"),
    port: int = typer.Option(8000, help="待ち受けポート"),
    reload: bool = typer.Option(False, help="オートリロード"),
) -> None:
    """ダッシュボードと API を起動する。"""

    import uvicorn

    init_db(force=True)
    uvicorn.run("kanoyamgt.api.main:app", host=host, port=port, reload=reload)


if __name__ == "__main__":  # pragma: no cover
    app()
