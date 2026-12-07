from __future__ import annotations

import logging
import struct

from openai import OpenAI

from app.config import get_settings
from app.scraper.metacritic import Review

log = logging.getLogger(__name__)

def is_configured() -> bool:
    settings = get_settings()
    return bool(settings.llm_base_url or settings.openrouter_api_key)


def _get_client() -> OpenAI | None:
    global _client, _client_key
    settings = get_settings()
    base_url = settings.llm_base_url or settings.openrouter_base_url
    api_key = settings.llm_api_key or settings.openrouter_api_key
    if not api_key and not settings.llm_base_url:
        return None
    key = (base_url, api_key)
    if _client is None or _client_key != key:
        _client = OpenAI(base_url=base_url, api_key=api_key or "not-needed")
        _client_key = key
    return _client

CRITIC_PROMPT = """Ты аналитик игровой прессы. Ниже — выдержки из рецензий критиков на игру "{title}".
Напиши краткое резюме на русском языке (5-8 предложений): что критикам нравится в игре, а что нет.
Формат:
**Нравится:** ...
**Не нравится:** ...
Пиши только по содержанию отзывов, без выдумок. Если отзывов мало, так и скажи."""

USER_PROMPT = """Ты аналитик игрового сообщества. Ниже — отзывы игроков на игру "{title}" (могут быть на разных языках).
Напиши краткое резюме на русском языке (5-8 предложений): что игрокам нравится в игре, а что нет.
Формат:
**Нравится:** ...
**Не нравится:** ...
Пиши только по содержанию отзывов, без выдумок. Если отзывов мало, так и скажи."""

LETSPLAY_PROMPT = """Ты аналитик игрового контента. Ниже — текстовая расшифровка популярного летсплея по игре "{title}".
Сделай заключение на русском языке (5-10 предложений): о чём рассказывает блогер, какое впечатление производит игра,
какие сильные и слабые стороны он отмечает. Пиши только по содержанию расшифровки."""

_client: OpenAI | None = None
_client_key: tuple[str, str] | None = None


def _chat(system_prompt: str, user_content: str, max_tokens: int = 3000) -> str | None:
    client = _get_client()
    if client is None:
        log.info("OpenRouter не настроен, пропускаю LLM-вызов")
        return None
    settings = get_settings()
    try:
        resp = client.chat.completions.create(
            model=settings.llm_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            max_tokens=max_tokens,
            temperature=0.3,
        )
        return (resp.choices[0].message.content or "").strip() or None
    except Exception:
        log.exception("Ошибка вызова LLM")
        return None


def _format_reviews(reviews: list[Review], max_reviews: int) -> str:
    limit = min(40_000, get_settings().llm_max_input_chars)
    lines = []
    total = 0
    for r in reviews[:max_reviews]:
        line = f"[{r.score if r.score is not None else '?'}] {r.author}: {r.text}"
        if total + len(line) > limit:
            break
        lines.append(line)
        total += len(line)
    return "\n\n".join(lines)


def summarize_critic_reviews(title: str, reviews: list[Review]) -> str | None:
    if not reviews:
        return None
    content = _format_reviews(reviews, get_settings().max_reviews_per_type)
    return _chat(CRITIC_PROMPT.format(title=title), content)


def summarize_user_reviews(title: str, reviews: list[Review]) -> str | None:
    if not reviews:
        return None
    content = _format_reviews(reviews, get_settings().max_reviews_per_type)
    return _chat(USER_PROMPT.format(title=title), content)


def summarize_letsplay(title: str, transcript: str) -> str | None:
    if not transcript.strip():
        return None
    limit = get_settings().llm_max_input_chars
    return _chat(LETSPLAY_PROMPT.format(title=title), transcript[:limit], max_tokens=4000)


def get_embedding(text: str) -> bytes | None:
    client = _get_client()
    if client is None:
        return None
    settings = get_settings()
    try:
        resp = client.embeddings.create(model=settings.embedding_model, input=text[:8000])
        vector = resp.data[0].embedding
        return struct.pack(f"<{len(vector)}f", *vector)
    except Exception:
        log.exception("Ошибка получения эмбеддинга")
        return None


def unpack_embedding(blob: bytes) -> list[float]:
    count = len(blob) // 4
    return list(struct.unpack(f"<{count}f", blob))


def build_game_text(title: str, description: str | None, genres: str | None, platforms: list[str]) -> str:
    parts = [title]
    if genres:
        parts.append(f"Жанры: {genres}")
    if platforms:
        parts.append(f"Платформы: {', '.join(platforms)}")
    if description:
        parts.append(description[:2000])
    return "\n".join(parts)
