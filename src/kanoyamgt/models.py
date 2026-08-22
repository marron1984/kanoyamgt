"""ORM モデル。

収集（rate_snapshots）→ 集計（market_daily）→ 推奨（price_recommendations）
→ 承認（price_decisions）→ 反映（publish_logs）という一方向の流れで持つ。
過去に何をいくらで出したかを必ず追えるよう、更新ではなく履歴で積む。
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from .clock import now_utc


class Base(DeclarativeBase):
    pass


class Competitor(Base):
    """競合施設マスタ（config/competitors.yaml から同期）。"""

    __tablename__ = "competitors"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    tier: Mapped[str] = mapped_column(String(32), default="direct")
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    rakuten_hotel_no: Mapped[str | None] = mapped_column(String(32), default=None)
    note: Mapped[str | None] = mapped_column(Text, default=None)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class RateSnapshot(Base):
    """ある調査日に見えた、ある施設・ある宿泊日の販売価格。

    同じ (collected_on, source, competitor_code, stay_date, plan_key) は
    1行に上書きする（1日に複数回走らせても行が膨らまないように）。
    """

    __tablename__ = "rate_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "collected_on",
            "source",
            "competitor_code",
            "stay_date",
            "plan_key",
            name="uq_rate_snapshot",
        ),
        Index("ix_rate_snapshot_stay", "stay_date", "collected_on"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    collected_on: Mapped[date] = mapped_column(Date, index=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    source: Mapped[str] = mapped_column(String(32))  # rakuten / manual / sample ...
    competitor_code: Mapped[str] = mapped_column(String(64), index=True)
    competitor_name: Mapped[str] = mapped_column(String(255))
    stay_date: Mapped[date] = mapped_column(Date, index=True)
    los: Mapped[int] = mapped_column(Integer, default=1)
    occupancy: Mapped[int] = mapped_column(Integer, default=2)
    plan_key: Mapped[str] = mapped_column(String(255), default="")
    plan_name: Mapped[str | None] = mapped_column(String(255), default=None)
    room_name: Mapped[str | None] = mapped_column(String(255), default=None)
    # 1名1泊あたりの税込価格に正規化して入れる（比較の土台を揃えるため）
    price_per_person: Mapped[float | None] = mapped_column(Float, default=None)
    # 収集元がそのまま返した金額（正規化前）
    raw_price: Mapped[float | None] = mapped_column(Float, default=None)
    currency: Mapped[str] = mapped_column(String(8), default="JPY")
    is_available: Mapped[bool] = mapped_column(Boolean, default=True)
    meal_type: Mapped[str | None] = mapped_column(String(32), default=None)
    payload: Mapped[dict | None] = mapped_column(JSON, default=None)


class MarketDaily(Base):
    """宿泊日ごとの市場サマリ（rate_snapshots を集計したもの）。"""

    __tablename__ = "market_daily"
    __table_args__ = (
        UniqueConstraint("stay_date", "collected_on", name="uq_market_daily"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    stay_date: Mapped[date] = mapped_column(Date, index=True)
    collected_on: Mapped[date] = mapped_column(Date, index=True)
    samples: Mapped[int] = mapped_column(Integer, default=0)
    available_samples: Mapped[int] = mapped_column(Integer, default=0)
    min_price: Mapped[float | None] = mapped_column(Float, default=None)
    p25_price: Mapped[float | None] = mapped_column(Float, default=None)
    median_price: Mapped[float | None] = mapped_column(Float, default=None)
    p75_price: Mapped[float | None] = mapped_column(Float, default=None)
    max_price: Mapped[float | None] = mapped_column(Float, default=None)
    weighted_price: Mapped[float | None] = mapped_column(Float, default=None)
    # 市場全体の空室率（競合の売れ行き = 需要の強さの代理指標）
    availability_rate: Mapped[float | None] = mapped_column(Float, default=None)
    # 平常時中央値に対する当日中央値の比率
    market_index: Mapped[float | None] = mapped_column(Float, default=None)


class Inventory(Base):
    """自社の日別在庫と現在価格（PMS / サイトコントローラーから取り込む）。"""

    __tablename__ = "inventory"
    __table_args__ = (UniqueConstraint("stay_date", "room_code", name="uq_inventory"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    stay_date: Mapped[date] = mapped_column(Date, index=True)
    room_code: Mapped[str] = mapped_column(String(32), index=True)
    units_total: Mapped[int] = mapped_column(Integer, default=1)
    units_sold: Mapped[int] = mapped_column(Integer, default=0)
    # 現在 OTA / 自社サイトに出している価格
    current_rate: Mapped[float | None] = mapped_column(Float, default=None)
    # 販売停止（メンテナンス・貸切など）
    closed: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)

    @property
    def units_left(self) -> int:
        return max(self.units_total - self.units_sold, 0)


class PriceRecommendation(Base):
    """推奨価格。1回の計算につき1行、履歴として積む。"""

    __tablename__ = "price_recommendations"
    __table_args__ = (
        Index("ix_reco_stay_room", "stay_date", "room_code", "computed_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    stay_date: Mapped[date] = mapped_column(Date, index=True)
    room_code: Mapped[str] = mapped_column(String(32), index=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    base_rate: Mapped[float] = mapped_column(Float)
    raw_price: Mapped[float] = mapped_column(Float)          # クリップ前
    recommended_price: Mapped[float] = mapped_column(Float)  # クリップ・丸め後
    current_price: Mapped[float | None] = mapped_column(Float, default=None)
    delta_pct: Mapped[float | None] = mapped_column(Float, default=None)
    floor_rate: Mapped[float] = mapped_column(Float, default=0.0)
    ceiling_rate: Mapped[float] = mapped_column(Float, default=0.0)
    factors: Mapped[dict] = mapped_column(JSON, default=dict)
    explanation: Mapped[str] = mapped_column(Text, default="")
    # pending / approved / rejected / published / skipped / no_change
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    occupancy_rate: Mapped[float | None] = mapped_column(Float, default=None)
    market_median: Mapped[float | None] = mapped_column(Float, default=None)

    decisions: Mapped[list[PriceDecision]] = relationship(
        back_populates="recommendation", cascade="all, delete-orphan"
    )


class PriceDecision(Base):
    """人の判断（承認 / 却下 / 手動上書き）。"""

    __tablename__ = "price_decisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    recommendation_id: Mapped[int] = mapped_column(
        ForeignKey("price_recommendations.id", ondelete="CASCADE"), index=True
    )
    actor: Mapped[str] = mapped_column(String(128), default="operator")
    action: Mapped[str] = mapped_column(String(32))  # approve / reject / override
    final_price: Mapped[float | None] = mapped_column(Float, default=None)
    note: Mapped[str | None] = mapped_column(Text, default=None)
    decided_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)

    recommendation: Mapped[PriceRecommendation] = relationship(back_populates="decisions")


class PublishLog(Base):
    """サイトコントローラー等への反映履歴。"""

    __tablename__ = "publish_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    stay_date: Mapped[date] = mapped_column(Date, index=True)
    room_code: Mapped[str] = mapped_column(String(32))
    price: Mapped[float] = mapped_column(Float)
    connector: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32))  # ok / error / dryrun
    message: Mapped[str | None] = mapped_column(Text, default=None)
    recommendation_id: Mapped[int | None] = mapped_column(Integer, default=None)
    published_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)


class ExportFile(Base):
    """反映のたびに生成した CSV の実体。

    ホスティング上ではコンテナのディスクが再起動で消えるため、
    「先週どの内容をアップロードしたか」をファイルとして残せない。
    送った中身そのものを DB に持たせて、いつでも同じものを取り直せるようにする。
    """

    __tablename__ = "export_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc, index=True)
    filename: Mapped[str] = mapped_column(String(255))
    connector: Mapped[str] = mapped_column(String(32))
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    content: Mapped[str] = mapped_column(Text)


class JobRun(Base):
    """バッチの実行記録（毎朝ちゃんと動いたかを確認するため）。"""

    __tablename__ = "job_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    job: Mapped[str] = mapped_column(String(64), index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=now_utc)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, default=None)
    status: Mapped[str] = mapped_column(String(32), default="running")
    detail: Mapped[dict | None] = mapped_column(JSON, default=None)
