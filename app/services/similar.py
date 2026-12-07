from __future__ import annotations

import math

from sqlalchemy.orm import Session, joinedload

from app.models import Game
from app.services.llm import unpack_embedding

SIMILAR_LIMIT = 5


def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _heuristic_score(game: Game, other: Game) -> float:
    score = 0.0
    genres_a, genres_b = set(game.genre_list()), set(other.genre_list())
    if genres_a and genres_b:
        score += 2.0 * len(genres_a & genres_b) / len(genres_a | genres_b)
    plats_a = {p.platform for p in game.platform_scores}
    plats_b = {p.platform for p in other.platform_scores}
    if plats_a and plats_b:
        score += len(plats_a & plats_b) / len(plats_a | plats_b)
    if game.developer and game.developer == other.developer:
        score += 1.0
    return score


def _similarity(game: Game, other: Game, target_embedding: list[float] | None) -> float:
    if target_embedding is not None and other.embedding:
        return _cosine(target_embedding, unpack_embedding(other.embedding))
    return _heuristic_score(game, other)


def _top_similar(game: Game, others: list[Game], limit: int) -> list[tuple[Game, float]]:
    target = unpack_embedding(game.embedding) if game.embedding else None
    use_embeddings = target is not None and any(o.embedding for o in others)
    scored = sorted(
        (
            (o, _similarity(game, o, target if use_embeddings else None))
            for o in others
        ),
        key=lambda t: t[1],
        reverse=True,
    )
    positive = [(o, s) for o, s in scored if s > 0]
    return (positive or scored)[:limit]


def find_similar(session: Session, game: Game, limit: int = SIMILAR_LIMIT) -> list[Game]:
    others = (
        session.query(Game)
        .options(joinedload(Game.platform_scores))
        .filter(Game.id != game.id)
        .all()
    )
    return [o for o, _ in _top_similar(game, others, limit)]


def refresh_all(session: Session, limit: int = SIMILAR_LIMIT) -> int:
    games = session.query(Game).options(joinedload(Game.platform_scores)).all()
    if len(games) < 2:
        return 0
    for game in games:
        others = [o for o in games if o.id != game.id]
        game.similar = [
            {"id": o.id, "score": round(score, 4)} for o, score in _top_similar(game, others, limit)
        ]
    session.flush()
    return len(games)
