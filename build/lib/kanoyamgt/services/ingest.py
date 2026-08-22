"""レート収集と市場指標の集計。

流れ:
  1. config/competitors.yaml を DB に同期
  2. 有効なコレクターを順に回して rate_snapshots に保存（同日再実行は上書き）
  3. 宿泊日ごとに集計して market_daily を作る
"""

from __future__ import annotations

import logging
import statistics
import time
from collections.abc import Iterator
from datetime import date, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..clock import now_utc, today
from ..collectors import CollectorError, SearchRequest, build_collector
from ..config import get_competitors, get_property, get_settings
from ..models import Competitor, JobRun, MarketDaily, RateSnapshot
from ..pricing import calendar as cal

logger = logging.getLogger(__name__)


def date_range(as_of: date, horizon_days: int) -> list[date]:
    """調査対象の宿泊日一覧（当日から horizon 日先まで）。"""

    return [as_of + timedelta(days=i) for i in range(horizon_days + 1)]


def sync_competitors(session: Session) -> int:
    """YAML の競合マスタを DB に反映する（YAML が正）。"""

    configured = {c.code: c for c in get_competitors()}
    existing = {c.code: c for c in session.scalars(select(Competitor)).all()}

    for code, cfg in configured.items():
        row = existing.get(code)
        if row is None:
            row = Competitor(code=code)
            session.add(row)
        row.name = cfg.name
        row.tier = cfg.tier
        row.weight = cfg.weight
        row.rakuten_hotel_no = cfg.rakuten_hotel_no or None
        row.note = cfg.note or None
        row.active = True
        row.updated_at = now_utc()

    # YAML から消えたものは無効化する（履歴は残す）
    for code, row in existing.items():
        if code not in configured:
            row.active = False

    session.flush()
    return len(configured)


#: 1回の外部呼び出しで扱う宿泊日数。
#: 途中で打ち切られても、収集済みの日は確定した状態で残るようにするための区切り。
CHUNK_DAYS = 7


def _chunks(items: list[date], size: int) -> Iterator[list[date]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def collect_rates(
    session: Session,
    as_of: date | None = None,
    horizon_days: int | None = None,
    occupancy: int | None = None,
    collector_names: list[str] | None = None,
    date_from: date | None = None,
    budget_seconds: float | None = None,
) -> dict:
    """全コレクターを回して rate_snapshots を更新する。

    宿泊日を数日ずつに区切って収集する。理由は2つある。

    * サーバレス（Vercel など）は1リクエストの実行時間に上限がある。
      120日ぶんを一息に取ろうとすると必ず途中で殺され、何も残らない。
      区切っておけば、時間切れでも「ここまでは今日のレートが入っている」状態で終われる。
    * 古い行の入れ替えを区切り単位に閉じられる。全消ししてから入れ直す作りだと、
      途中で落ちた瞬間にその日のデータが丸ごと消える。

    budget_seconds を渡すと、その秒数を目安に切りのいいところで打ち切り、
    どこまで進んだかを返す（`truncated` と `collected_through`）。
    """

    settings = get_settings()
    prop = get_property()
    as_of = as_of or today()
    horizon_days = horizon_days if horizon_days is not None else settings.horizon_days
    occupancy = occupancy or prop.default_occupancy
    names = collector_names or settings.collector_names
    if budget_seconds is None:
        budget_seconds = settings.request_budget_seconds or None
    deadline = (time.monotonic() + budget_seconds) if budget_seconds else None

    job = JobRun(job="collect_rates", started_at=now_utc())
    session.add(job)
    session.flush()

    sync_competitors(session)
    start = date_from or as_of
    stay_dates = [start + timedelta(days=i) for i in range(horizon_days + 1)]

    summary: dict = {
        "as_of": as_of.isoformat(),
        "collectors": {},
        "saved": 0,
        "errors": [],
        "truncated": False,
        "collected_through": None,
    }

    for name in names:
        try:
            collector = build_collector(name)
            ok, reason = collector.available()
            if not ok:
                logger.warning("コレクター %s をスキップ: %s", name, reason)
                summary["collectors"][name] = {"skipped": reason}
                continue
        except CollectorError as exc:
            logger.error("コレクター %s を作れませんでした: %s", name, exc)
            summary["collectors"][name] = {"error": str(exc)}
            summary["errors"].append(f"{name}: {exc}")
            continue

        saved = 0
        done_through: date | None = None

        for chunk in _chunks(stay_dates, CHUNK_DAYS):
            # 最初の区切りだけは必ず走らせる。
            # 予算が極端に短くても「1件も取れずに終わる」状態にはしない。
            if done_through is not None and deadline is not None and time.monotonic() >= deadline:
                summary["truncated"] = True
                logger.info("時間上限に達したため %s の収集を %s までで打ち切ります", name, done_through)
                break

            request = SearchRequest(stay_dates=chunk, occupancy=occupancy, los=1)
            try:
                rates = collector.collect(request)
            except CollectorError as exc:
                logger.error("コレクター %s が失敗: %s", name, exc)
                summary["collectors"][name] = {"error": str(exc), "saved": saved}
                summary["errors"].append(f"{name}: {exc}")
                break

            # この区切りぶんだけ入れ替える。
            # 「前回は取れたが今回は満室で取れなかった」プランを残さないための総入れ替えだが、
            # 範囲を区切ることで、収集していない日を巻き添えにしない。
            session.execute(
                delete(RateSnapshot).where(
                    RateSnapshot.collected_on == as_of,
                    RateSnapshot.source == name,
                    RateSnapshot.stay_date.in_(chunk),
                )
            )
            seen: set[tuple] = set()
            for rate in rates:
                key = (rate.competitor_code, rate.stay_date, rate.plan_key)
                if key in seen:
                    continue
                seen.add(key)
                session.add(
                    RateSnapshot(
                        collected_on=as_of,
                        collected_at=now_utc(),
                        source=name,
                        competitor_code=rate.competitor_code,
                        competitor_name=rate.competitor_name,
                        stay_date=rate.stay_date,
                        los=rate.los,
                        occupancy=rate.occupancy,
                        plan_key=rate.plan_key,
                        plan_name=rate.plan_name,
                        room_name=rate.room_name,
                        price_per_person=rate.price_per_person,
                        raw_price=rate.raw_price,
                        currency=rate.currency,
                        is_available=rate.is_available,
                        meal_type=rate.meal_type,
                        payload=rate.payload or None,
                    )
                )
                saved += 1

            session.flush()
            done_through = chunk[-1]

        if "error" not in summary["collectors"].get(name, {}):
            summary["collectors"][name] = {"saved": saved}
        summary["saved"] += saved
        if done_through is not None:
            current = summary["collected_through"]
            if current is None or done_through.isoformat() < current:
                summary["collected_through"] = done_through.isoformat()

    session.flush()
    market = aggregate_market(session, as_of=as_of, stay_dates=stay_dates)
    summary["market_days"] = market

    job.finished_at = now_utc()
    job.status = "error" if summary["errors"] else "ok"
    job.detail = summary
    session.flush()
    return summary


# ----------------------------------------------------------------------
def _best_price_per_competitor(rows: list[RateSnapshot]) -> dict[str, float]:
    """施設ごとの「最安の空室プラン」を1つ選ぶ。

    1施設が何十プランも返してくるので、そのまま中央値を取ると
    プラン数の多い施設に引っ張られる。施設単位に畳んでから集計する。
    """

    best: dict[str, float] = {}
    for row in rows:
        if not row.is_available or row.price_per_person is None:
            continue
        current = best.get(row.competitor_code)
        if current is None or row.price_per_person < current:
            best[row.competitor_code] = row.price_per_person
    return best


def _weight_for(code: str) -> float:
    for comp in get_competitors():
        if comp.code == code:
            return comp.weight
    return 1.0


def _calendar_multiplier(day: date) -> float:
    """暦だけで説明できる部分（曜日 × シーズン × イベント）。"""

    dow, _ = cal.dow_factor(day)
    season, _ = cal.season_factor(day)
    event, _ = cal.event_factor(day)
    return dow * season * event


def aggregate_market(
    session: Session, as_of: date, stay_dates: list[date] | None = None
) -> int:
    """rate_snapshots を宿泊日ごとに畳んで market_daily を作る。

    market_index は「暦要因を除いた残差」を施設ごとに出してから中央値を取る:

        ratio_c(d) = 価格_c(d) / (施設cの平常水準 × 暦係数(d))
        index(d)   = median_c ratio_c(d)

    施設ごとに正規化してから畳むのが肝で、単純に「その日の中央値 ÷ 全期間の中央値」
    にすると、高価格帯の施設が満室で母集団から抜けただけで指数が下がってしまう。
    暦係数で割っているので、曜日・シーズン係数との二重計上にもならない。
    「土曜だから高い」ではなく「同じ土曜の中でもこの日は特別に高い」だけを拾える。
    """

    rows = session.scalars(
        select(RateSnapshot).where(RateSnapshot.collected_on == as_of)
    ).all()
    if not rows:
        return 0

    by_date: dict[date, list[RateSnapshot]] = {}
    for row in rows:
        by_date.setdefault(row.stay_date, []).append(row)

    stats: dict[date, dict] = {}
    for stay_date, day_rows in by_date.items():
        best = _best_price_per_competitor(day_rows)
        prices = sorted(best.values())
        total_facilities = len({r.competitor_code for r in day_rows})
        entry: dict = {
            "samples": total_facilities,
            "available_samples": len(prices),
            "availability_rate": (len(prices) / total_facilities) if total_facilities else None,
        }
        if prices:
            entry.update(
                {
                    "min": prices[0],
                    "max": prices[-1],
                    "median": statistics.median(prices),
                    "p25": _percentile(prices, 0.25),
                    "p75": _percentile(prices, 0.75),
                    "weighted": _weighted_mean(best),
                }
            )
        stats[stay_date] = entry

    # 施設ごとの平常水準（暦要因を除いた価格の中央値）
    per_facility: dict[str, list[float]] = {}
    for stay_date, day_rows in by_date.items():
        multiplier = _calendar_multiplier(stay_date) or 1.0
        for code, price in _best_price_per_competitor(day_rows).items():
            per_facility.setdefault(code, []).append(price / multiplier)
    baselines = {
        code: statistics.median(values) for code, values in per_facility.items() if values
    }

    # 宿泊日ごとに「各施設が自分の平常水準より何割高いか」の中央値を取る
    ratios: dict[date, float] = {}
    for stay_date, day_rows in by_date.items():
        multiplier = _calendar_multiplier(stay_date) or 1.0
        deviations = [
            (price / multiplier) / baselines[code]
            for code, price in _best_price_per_competitor(day_rows).items()
            if baselines.get(code)
        ]
        if deviations:
            ratios[stay_date] = statistics.median(deviations)

    # 期間全体で中央値が 1.0 になるよう正規化する。
    # こうしないと指数全体が 1 より上（下）に寄ったときに、
    # 市場係数が恒常的な値上げ（値下げ）として効いてしまう。
    center = statistics.median(ratios.values()) if ratios else 1.0
    if center:
        ratios = {d: v / center for d, v in ratios.items()}

    wanted = set(stay_dates) if stay_dates else set(stats)
    written = 0
    for stay_date, entry in stats.items():
        if stay_date not in wanted:
            continue
        index = round(ratios[stay_date], 4) if stay_date in ratios else None

        row = session.scalar(
            select(MarketDaily).where(
                MarketDaily.stay_date == stay_date, MarketDaily.collected_on == as_of
            )
        )
        if row is None:
            row = MarketDaily(stay_date=stay_date, collected_on=as_of)
            session.add(row)

        row.samples = entry["samples"]
        row.available_samples = entry["available_samples"]
        row.availability_rate = entry["availability_rate"]
        row.min_price = entry.get("min")
        row.p25_price = entry.get("p25")
        row.median_price = entry.get("median")
        row.p75_price = entry.get("p75")
        row.max_price = entry.get("max")
        row.weighted_price = entry.get("weighted")
        row.market_index = index
        written += 1

    session.flush()
    return written


def _percentile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        raise ValueError("空のリストにパーセンタイルは計算できません")
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = (len(sorted_values) - 1) * q
    low = int(pos)
    high = min(low + 1, len(sorted_values) - 1)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (pos - low)


def _weighted_mean(best: dict[str, float]) -> float:
    total_w = sum(_weight_for(code) for code in best) or 1.0
    return sum(price * _weight_for(code) for code, price in best.items()) / total_w
