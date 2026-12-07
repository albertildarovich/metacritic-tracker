from __future__ import annotations

import logging
import re

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)

SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"


def is_configured() -> bool:
    return bool(get_settings().youtube_api_key)


def search_videos(query: str, max_results: int = 1) -> list[tuple[str, str]]:
    settings = get_settings()
    if not settings.youtube_api_key:
        return []
    try:
        resp = httpx.get(
            SEARCH_URL,
            params={
                "part": "snippet",
                "q": query,
                "type": "video",
                "order": "viewCount",
                "maxResults": max_results,
                "key": settings.youtube_api_key,
            },
            timeout=30,
        )
        resp.raise_for_status()
        return [
            (
                f"https://www.youtube.com/watch?v={item['id']['videoId']}",
                item["snippet"].get("title", ""),
            )
            for item in resp.json().get("items", [])
        ]
    except Exception:
        log.exception("Ошибка поиска YouTube: %s", query)
        return []


def find_trailer(title: str, max_candidates: int = 5) -> str | None:
    for url, video_title in search_videos(f"{title} official trailer", max_results=max_candidates):
        if _is_relevant(title, video_title):
            return url
    return None


def _video_id_from_url(url: str) -> str | None:
    m = re.search(r"[?&]v=([\w-]{11})", url) or re.search(r"youtu\.be/([\w-]{11})", url)
    return m.group(1) if m else None


def get_transcript(video_url: str, max_chars: int = 60_000) -> str | None:
    video_id = _video_id_from_url(video_url)
    if not video_id:
        return None
    try:
        from youtube_transcript_api import YouTubeTranscriptApi

        api = YouTubeTranscriptApi()
        try:
            transcript = api.fetch(video_id, languages=["ru", "en"])
        except Exception:
            transcript = api.fetch(video_id)
        text = " ".join(snippet.text for snippet in transcript.snippets)
        text = " ".join(text.split())
        return text[:max_chars] if text else None
    except Exception as exc:
        log.info("Субтитры недоступны для %s (%s)", video_url, type(exc).__name__)
        return None


MIN_TRANSCRIPT_CHARS = 2000


def _normalize(text: str) -> str:
    return re.sub(r"[^\w\s]", "", text.lower())


def _is_relevant(game_title: str, video_title: str) -> bool:
    game = _normalize(game_title)
    video = _normalize(video_title)
    if game and game in video:
        return True
    words = [w for w in game.split() if len(w) > 3]
    return bool(words) and all(w in video for w in words[:3])


def find_letsplay_with_transcript(title: str, max_candidates: int = 10) -> tuple[str | None, str | None]:
    candidates = search_videos(f"{title} lets play", max_results=max_candidates)
    relevant = [(url, vt) for url, vt in candidates if _is_relevant(title, vt)] or candidates

    fallback_url: str | None = None
    for url, _vt in relevant:
        transcript = get_transcript(url)
        if transcript and len(transcript) >= MIN_TRANSCRIPT_CHARS:
            return url, transcript
        if transcript and fallback_url is None:
            fallback_url = url
        log.info("Летсплей %s не подошёл (транскрипт: %s), пробую следующий",
                 url, len(transcript) if transcript else 0)
    if fallback_url:
        return fallback_url, get_transcript(fallback_url)
    return (relevant[0][0], None) if relevant else (None, None)
