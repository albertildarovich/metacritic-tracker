from __future__ import annotations

import argparse
import logging

from app.config import get_settings
from app.db import SessionLocal, init_db
from app.models import CrawlRun, Game
from app.scraper.metacritic import GameRef, MetacriticClient
from app.services import pipeline

log = logging.getLogger(__name__)


def _enrich_youtube(session, game: Game) -> None:
    from app.services import llm, youtube

    if not game.video_url:
        game.video_url = youtube.find_trailer(game.title)
    if not game.letsplay_url:
        url, transcript = youtube.find_letsplay_with_transcript(game.title)
        if url:
            game.letsplay_url = url
            if transcript and llm.is_configured():
                game.letsplay_summary = llm.summarize_letsplay(game.title, transcript)
    session.flush()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0, help="максимум игр (0 — все подходящие)")
    parser.add_argument("--all", action="store_true", help="обновить все игры, не только без резюме")
    parser.add_argument(
        "--youtube-only",
        action="store_true",
        help="только видео/летсплеи (без перескрапинга Metacritic и резюме отзывов)",
    )
    args = parser.parse_args()

    init_db()
    session = SessionLocal()
    query = session.query(Game).order_by(Game.metascore.desc().nulls_last())
    if args.youtube_only:
        query = query.filter((Game.video_url.is_(None)) | (Game.letsplay_url.is_(None)))
    elif not args.all:
        query = query.filter((Game.critic_summary.is_(None)) | (Game.user_summary.is_(None)))
    games = query.all()
    if args.limit:
        games = games[: args.limit]

    if not games:
        print("Нет игр для обогащения.")
        return

    settings = get_settings()
    run = CrawlRun(trigger="manual", source="enrich", stage="enrich", games_found=len(games))
    session.add(run)
    session.commit()
    print(f"Обогащаем {len(games)} игр (run #{run.id})")

    client = MetacriticClient(
        base_url=settings.metacritic_base_url,
        delay=settings.request_delay_seconds,
        cache_dir=settings.cache_dir,
    )
    try:
        for i, game in enumerate(games, 1):
            run.stage = f"game {i}/{len(games)}"
            run.current_game = game.title
            session.commit()
            try:
                if args.youtube_only:
                    _enrich_youtube(session, game)
                else:
                    ref = GameRef(slug=game.slug, title=game.title, metascore=game.metascore)
                    pipeline._process_game(session, run, ref, client, settings)
                run.games_updated += 1
                session.commit()
                print(f"[{i}/{len(games)}] {game.title} — ок")
            except Exception as exc:
                session.rollback()
                run.add_log(f"Ошибка обогащения {game.slug}: {exc}")
                session.commit()
                print(f"[{i}/{len(games)}] {game.title} — ошибка: {exc}")
        run.status = "success"
    finally:
        run.stage = "done"
        run.current_game = None
        from datetime import datetime, timezone

        run.finished_at = datetime.now(timezone.utc)
        session.commit()
        client.close()
        session.close()
    print(f"Готово: обновлено {run.games_updated} из {len(games)}")


if __name__ == "__main__":
    main()
