from __future__ import annotations

import logging
import threading
import traceback
from datetime import date, datetime, timezone

from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.models import CrawlRun, Game, PlatformScore, get_state, mark_processed, reset_state_for_today
from app.scraper.metacritic import GameRef, MetacriticClient
from app.services import llm, similar, youtube

log = logging.getLogger(__name__)

_run_lock = threading.Lock()


class AlreadyRunningError(RuntimeError):


_ACQUIRE_SQL = """
INSERT INTO crawl_runs (started_at, status, trigger, stage, games_found, games_created, games_updated, log)
SELECT :now, 'running', :trigger, 'starting', 0, 0, 0, '[]'
WHERE NOT EXISTS (SELECT 1 FROM crawl_runs WHERE status = 'running')
"""


def _acquire_run(session: Session, trigger: str) -> CrawlRun | None:
    from sqlalchemy import text

    result = session.execute(
        text(_ACQUIRE_SQL), {"now": datetime.now(timezone.utc), "trigger": trigger}
    )
    session.commit()
    if result.rowcount == 0:
        return None
    return session.query(CrawlRun).order_by(CrawlRun.id.desc()).first()


def mark_interrupted_runs(session: Session) -> int:
    count = (
        session.query(CrawlRun)
        .filter(CrawlRun.status == "running")
        .update(
            {
                "status": "interrupted",
                "stage": "interrupted",
                "finished_at": datetime.now(timezone.utc),
            },
            synchronize_session=False,
        )
    )
    session.commit()
    if count:
        log.warning("Помечено прерванными запусков: %s", count)
    return count


def start_pipeline_async(session_factory: sessionmaker, trigger: str) -> bool:
    if not _run_lock.acquire(blocking=False):
        return False
    session = session_factory()
    try:
        busy = session.query(CrawlRun).filter(CrawlRun.status == "running").first() is not None
    finally:
        session.close()
    if busy:
        _run_lock.release()
        return False
    thread = threading.Thread(
        target=_run_guarded, args=(session_factory, trigger), daemon=True, name="crawl-pipeline"
    )
    thread.start()
    return True


def _run_guarded(session_factory: sessionmaker, trigger: str) -> None:
    try:
        run_pipeline(session_factory, trigger)
    except AlreadyRunningError:
        log.info("Обход пропущен: уже выполняется в другом процессе")
    finally:
        _run_lock.release()


def run_pipeline(session_factory: sessionmaker, trigger: str = "manual") -> CrawlRun:
    settings = get_settings()
    session = session_factory()
    run = _acquire_run(session, trigger)
    if run is None:
        session.close()
        raise AlreadyRunningError("обход уже выполняется")
    log.info("Запуск обхода #%s (%s)", run.id, trigger)
    try:
        _pipeline_body(session, run, settings)
        run.status = "success"
        run.stage = "done"
        run.add_log(f"Готово: создано {run.games_created}, обновлено {run.games_updated}")
    except Exception as exc:
        log.exception("Обход #%s завершился ошибкой", run.id)
        run.status = "failed"
        run.stage = "failed"
        run.error = f"{exc}\n{traceback.format_exc()[-2000:]}"
    finally:
        run.finished_at = datetime.now(timezone.utc)
        run.current_game = None
        session.commit()
        session.close()
    return run


def _pipeline_body(session: Session, run: CrawlRun, settings: Settings) -> None:
    state = get_state(session)
    today = date.today().isoformat()
    if state.current_day != today:
        reset_state_for_today(state, today)
        session.commit()
        run.add_log(f"Новый день {today}: сброс состояния, начинаем с New Releases")

    client = MetacriticClient(
        base_url=settings.metacritic_base_url,
        delay=settings.request_delay_seconds,
        cache_dir=settings.cache_dir,
    )
    try:
        refs = _select_games(session, run, state, client, settings)
        if not refs:
            run.add_log("Новых игр для обработки не найдено")
            run.stage = "nothing_to_do"
            return
        run.games_found = len(refs)
        run.add_log(f"Выбрано {len(refs)} игр (источник: {run.source})")
        session.commit()

        for i, ref in enumerate(refs, 1):
            run.stage = f"game {i}/{len(refs)}"
            run.current_game = ref.title
            session.commit()
            try:
                created = _process_game(session, run, ref, client, settings)
                if created:
                    run.games_created += 1
                else:
                    run.games_updated += 1
                mark_processed(state, [ref.slug])
                session.commit()
            except Exception as exc:
                session.rollback()
                run.add_log(f"Ошибка обработки {ref.slug}: {exc}")
                session.commit()

        run.stage = "similar games"
        session.commit()
        updated = similar.refresh_all(session)
        session.commit()
        run.add_log(f"Похожие игры пересчитаны для {updated} игр")
    finally:
        client.close()


def _select_games(
    session: Session, run: CrawlRun, state, client: MetacriticClient, settings: Settings
) -> list[GameRef]:
    processed = set(state.processed_slugs or [])
    run.stage = "selecting games"

    if state.browse_page == 0:
        run.source = "new_releases"
        refs = client.fetch_new_releases()
        state.browse_page = 1
        run.add_log(f"New Releases: получено {len(refs)} игр")
    else:
        run.source = "browse"
        page = state.browse_page
        refs = client.fetch_browse_page(page)
        state.browse_page = page + 1
        run.add_log(f"Browse страница {page}: получено {len(refs)} игр")

    fresh = [r for r in refs if r.slug not in processed][: settings.games_per_run]
    session.commit()
    return fresh


def _process_game(
    session: Session, run: CrawlRun, ref: GameRef, client: MetacriticClient, settings: Settings
) -> bool:
    game = session.query(Game).filter(Game.slug == ref.slug).first()
    created = game is None
    if created:
        game = Game(slug=ref.slug, url=f"{settings.metacritic_base_url}/game/{ref.slug}/", title=ref.title)
        session.add(game)

    detail = client.fetch_game(ref.slug)
    details = client.fetch_details(ref.slug)

    game.title = detail.title or ref.title
    game.description = details.description or detail.description
    game.developer = detail.developer
    game.publisher = details.publisher
    game.release_date = details.release_date
    game.genres = ", ".join(details.genres) if details.genres else None
    game.image_url = detail.image_url or ref.image_url
    game.metascore = detail.metascore if detail.metascore is not None else ref.metascore
    game.userscore = detail.userscore
    game.last_crawled_at = datetime.now(timezone.utc)

    _upsert_platform_scores(session, game, detail.platforms, details.platforms)
    session.flush()

    critic_reviews = client.fetch_critic_reviews(ref.slug)
    user_reviews = client.fetch_user_reviews(ref.slug)
    run.add_log(
        f"{game.title}: metascore={game.metascore}, userscore={game.userscore}, "
        f"отзывов: {len(critic_reviews)} критиков / {len(user_reviews)} пользователей"
    )

    if llm.is_configured():
        game.critic_summary = llm.summarize_critic_reviews(game.title, critic_reviews) or game.critic_summary
        game.user_summary = llm.summarize_user_reviews(game.title, user_reviews) or game.user_summary
        if game.embedding is None:
            platforms = [p.platform for p in game.platform_scores]
            game.embedding = llm.get_embedding(
                llm.build_game_text(game.title, game.description, game.genres, platforms)
            )
    else:
        run.add_log("LLM не настроен — резюме и эмбеддинг пропущены")

    if not game.video_url:
        game.video_url = detail.video_url
        if not game.video_url and youtube.is_configured():
            game.video_url = youtube.find_trailer(game.title)

    if youtube.is_configured():
        if not game.letsplay_url:
            letsplay_url, transcript = youtube.find_letsplay_with_transcript(game.title)
            if letsplay_url:
                game.letsplay_url = letsplay_url
                if transcript and llm.is_configured():
                    game.letsplay_summary = llm.summarize_letsplay(game.title, transcript)
                elif transcript is None:
                    run.add_log(f"{game.title}: субтитры к летсплеям недоступны")

    session.flush()
    return created


def _upsert_platform_scores(
    session: Session,
    game: Game,
    platforms: list,
    details_platforms: list[str],
) -> None:
    existing = {p.platform: p for p in game.platform_scores}
    seen: set[str] = set()

    for entry in platforms:
        name = entry.name
        if name in seen:
            continue
        seen.add(name)
        row = existing.get(name)
        if row is None:
            row = PlatformScore(game_id=game.id, platform=name)
            session.add(row)
            game.platform_scores.append(row)
        row.metascore = entry.metascore

    for name in details_platforms:
        if name in seen:
            continue
        seen.add(name)
        row = existing.get(name)
        if row is None:
            row = PlatformScore(game_id=game.id, platform=name)
            session.add(row)
            game.platform_scores.append(row)
