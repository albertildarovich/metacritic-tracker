import json
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Game(Base):
    __tablename__ = "games"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(300), unique=True, index=True)
    url: Mapped[str] = mapped_column(String(500))
    title: Mapped[str] = mapped_column(String(500), index=True)
    image_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    developer: Mapped[str | None] = mapped_column(String(300), nullable=True)
    publisher: Mapped[str | None] = mapped_column(String(300), nullable=True)
    release_date: Mapped[str | None] = mapped_column(String(50), nullable=True)
    genres: Mapped[str | None] = mapped_column(String(500), nullable=True)

    metascore: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    userscore: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)

    video_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    critic_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    letsplay_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    letsplay_summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)

    # Кэш похожих игр: [{"id": int, "score": float}], пересчитывается после обхода
    similar: Mapped[list] = mapped_column(JSON, default=list)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    last_crawled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    platform_scores: Mapped[list["PlatformScore"]] = relationship(
        back_populates="game", cascade="all, delete-orphan", order_by="PlatformScore.platform"
    )

    def genre_list(self) -> list[str]:
        return [g.strip() for g in (self.genres or "").split(",") if g.strip()]


class PlatformScore(Base):
    __tablename__ = "platform_scores"
    __table_args__ = (UniqueConstraint("game_id", "platform", name="uq_game_platform"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("games.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(String(100), index=True)
    metascore: Mapped[int | None] = mapped_column(Integer, nullable=True)
    userscore: Mapped[float | None] = mapped_column(Float, nullable=True)

    game: Mapped[Game] = relationship(back_populates="platform_scores")


class CrawlRun(Base):
    __tablename__ = "crawl_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="running", index=True)
    trigger: Mapped[str] = mapped_column(String(20), default="scheduled")
    stage: Mapped[str] = mapped_column(String(100), default="starting")
    source: Mapped[str | None] = mapped_column(String(50), nullable=True)
    games_found: Mapped[int] = mapped_column(Integer, default=0)
    games_created: Mapped[int] = mapped_column(Integer, default=0)
    games_updated: Mapped[int] = mapped_column(Integer, default=0)
    current_game: Mapped[str | None] = mapped_column(String(300), nullable=True)
    log: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    def add_log(self, message: str) -> None:
        entries = list(self.log or [])
        entries.append({"ts": utcnow().isoformat(timespec="seconds"), "msg": message})
        self.log = entries[-500:]


class CrawlState(Base):
    __tablename__ = "crawl_state"

    id: Mapped[int] = mapped_column(primary_key=True)
    current_day: Mapped[str | None] = mapped_column(String(10), nullable=True)
    browse_page: Mapped[int] = mapped_column(Integer, default=0)
    processed_slugs: Mapped[list] = mapped_column(JSON, default=list)


def get_state(session) -> CrawlState:
    state = session.get(CrawlState, 1)
    if state is None:
        state = CrawlState(id=1, browse_page=0, processed_slugs=[])
        session.add(state)
        session.commit()
    return state


def reset_state_for_today(state: CrawlState, day: str) -> None:
    state.current_day = day
    state.browse_page = 0
    state.processed_slugs = []


def mark_processed(state: CrawlState, slugs: list[str]) -> None:
    processed = list(state.processed_slugs or [])
    processed.extend(s for s in slugs if s not in processed)
    state.processed_slugs = processed
