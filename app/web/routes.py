from __future__ import annotations

import math
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import asc, desc, func, or_, text
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.db import SessionLocal, get_db
from app.models import CrawlRun, Game, PlatformScore
from app.services.pipeline import start_pipeline_async
from app.services.similar import find_similar
from app.workers.scheduler import next_run_time

TEMPLATES_DIR = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def _md_lite(text: str) -> str:
    import html
    import re

    from markupsafe import Markup

    text = html.escape(text or "")
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"^\s*\*\s+", "• ", text, flags=re.MULTILINE)
    return Markup(text.replace("\n", "<br>\n"))


templates.env.filters["md"] = _md_lite

router = APIRouter()

PAGE_SIZE = 20


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("/", response_class=HTMLResponse)
def game_list(
    request: Request,
    q: str = Query("", description="Поиск по названию"),
    platform: str = Query("", description="Фильтр по платформе"),
    sort: str = Query("metascore", pattern="^(metascore|userscore|title|updated)$"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
    page: int = Query(1, ge=1),
    db: Session = Depends(get_db),
):
    query = db.query(Game).options(joinedload(Game.platform_scores))

    if q.strip():
        query = query.filter(Game.title.ilike(f"%{_escape_like(q.strip())}%", escape="\\"))
    if platform:
        query = query.join(PlatformScore, PlatformScore.game_id == Game.id).filter(
            PlatformScore.platform == platform
        )

    sort_columns = {
        "metascore": Game.metascore,
        "userscore": Game.userscore,
        "title": Game.title,
        "updated": Game.updated_at,
    }
    column = sort_columns[sort]
    direction = asc if order == "asc" else desc
    if sort in ("metascore", "userscore"):
        query = query.order_by(column.is_(None), direction(column))
    else:
        query = query.order_by(direction(column))

    total = query.count()
    pages = max(1, math.ceil(total / PAGE_SIZE))
    page = min(page, pages)
    games = query.offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE).all()

    platforms = [
        row[0]
        for row in db.query(PlatformScore.platform).distinct().order_by(PlatformScore.platform).all()
    ]

    return templates.TemplateResponse(
        request,
        "list.html",
        {
            "games": games,
            "total": total,
            "page": page,
            "pages": pages,
            "q": q,
            "platform": platform,
            "sort": sort,
            "order": order,
            "platforms": platforms,
        },
    )


def _similar_games(db: Session, game: Game) -> list[Game]:
    ids = [entry["id"] for entry in (game.similar or []) if isinstance(entry, dict)]
    if ids:
        by_id = {
            g.id: g
            for g in db.query(Game)
            .options(joinedload(Game.platform_scores))
            .filter(Game.id.in_(ids))
            .all()
        }
        ordered = [by_id[i] for i in ids if i in by_id]
        if ordered:
            return ordered
    return find_similar(db, game)


@router.get("/games/{game_id}", response_class=HTMLResponse)
def game_detail(game_id: int, request: Request, db: Session = Depends(get_db)):
    game = (
        db.query(Game)
        .options(joinedload(Game.platform_scores))
        .filter(Game.id == game_id)
        .first()
    )
    if not game:
        raise HTTPException(status_code=404, detail="Игра не найдена")
    return templates.TemplateResponse(
        request, "detail.html", {"game": game, "similar": _similar_games(db, game)}
    )


def _status_context(db: Session, token: str = "") -> dict:
    runs = db.query(CrawlRun).order_by(desc(CrawlRun.id)).limit(20).all()
    return {
        "runs": runs,
        "running": next((r for r in runs if r.status == "running"), None),
        "games_total": db.query(func.count(Game.id)).scalar(),
        "next_run": next_run_time(),
        "token": token,
    }


@router.get("/status", response_class=HTMLResponse)
def status_page(request: Request, db: Session = Depends(get_db)):
    token = request.query_params.get("token", "")
    return templates.TemplateResponse(request, "status.html", _status_context(db, token))


@router.get("/status/partial", response_class=HTMLResponse)
def status_partial(request: Request, db: Session = Depends(get_db)):
    token = request.query_params.get("token", "")
    return templates.TemplateResponse(
        request, "partials/status_content.html", _status_context(db, token)
    )


@router.post("/admin/run")
def run_now(token: str = Query("")):
    expected = get_settings().admin_token
    if expected and token != expected:
        raise HTTPException(status_code=403, detail="Неверный или отсутствующий ADMIN_TOKEN")
    started = start_pipeline_async(SessionLocal, trigger="manual")
    if not started:
        return RedirectResponse("/status?already_running=1", status_code=303)
    suffix = f"?token={token}" if token else ""
    return RedirectResponse(f"/status{suffix}", status_code=303)


@router.get("/healthz")
def healthz(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok"}


@router.get("/api/status")
def api_status(db: Session = Depends(get_db)):
    running = (
        db.query(CrawlRun)
        .filter(CrawlRun.status == "running")
        .order_by(desc(CrawlRun.id))
        .first()
    )
    last = db.query(CrawlRun).order_by(desc(CrawlRun.id)).first()
    return {
        "running": bool(running),
        "current": (
            {
                "id": running.id,
                "stage": running.stage,
                "current_game": running.current_game,
                "games_found": running.games_found,
                "games_created": running.games_created,
                "games_updated": running.games_updated,
            }
            if running
            else None
        ),
        "last_run_id": last.id if last else None,
        "games_total": db.query(func.count(Game.id)).scalar(),
    }
