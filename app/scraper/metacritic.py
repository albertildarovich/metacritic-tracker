from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field

import httpx
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

NEW_RELEASES_URL = "/game/"
BROWSE_NEW_URL = "/browse/game/all/all/all-time/new/"


@dataclass
class GameRef:
    slug: str
    title: str
    metascore: int | None = None
    image_url: str | None = None


@dataclass
class PlatformEntry:
    name: str
    metascore: int | None = None


@dataclass
class GameDetail:
    title: str
    description: str | None = None
    developer: str | None = None
    metascore: int | None = None
    userscore: float | None = None
    image_url: str | None = None
    video_url: str | None = None
    platforms: list[PlatformEntry] = field(default_factory=list)


@dataclass
class DetailsPage:
    description: str | None = None
    publisher: str | None = None
    release_date: str | None = None
    genres: list[str] = field(default_factory=list)
    platforms: list[str] = field(default_factory=list)


@dataclass
class Review:
    author: str
    score: int | None
    date: str | None
    text: str
    platform: str | None = None


def _slug_from_href(href: str) -> str:
    return href.strip("/").split("/")[-1]


def _parse_score(text: str) -> int | None:
    m = re.search(r"\b(\d{1,3})\b", text or "")
    return int(m.group(1)) if m else None


def parse_new_releases(html: str) -> list[GameRef]:
    soup = BeautifulSoup(html, "lxml")
    header = soup.find(lambda t: t.name in ("h2", "h3") and t.get_text(strip=True) == "New Releases")
    if not header:
        return []
    carousel = header.find_parent("div", class_="global-carousel")
    if not carousel:
        return []
    refs: list[GameRef] = []
    seen: set[str] = set()
    for a in carousel.select('a[href^="/game/"]'):
        slug = _slug_from_href(a["href"])
        if slug in seen:
            continue
        seen.add(slug)
        img = a.find("img")
        text = a.get_text(" ", strip=True)
        m = re.match(r"^(.*?)\s+(\d{1,3})\s+(?:Universal Acclaim|Generally Favorable|Mixed or Average|Generally Unfavorable|Overwhelming Dislike|tbd).*$", text)
        title = m.group(1) if m else text
        refs.append(
            GameRef(
                slug=slug,
                title=title,
                metascore=int(m.group(2)) if m else None,
                image_url=(img.get("src") or img.get("data-src")) if img else None,
            )
        )
    return refs


def parse_browse_page(html: str) -> list[GameRef]:
    soup = BeautifulSoup(html, "lxml")
    refs: list[GameRef] = []
    seen: set[str] = set()
    for a in soup.select('[data-testid="filter-results"] a[href^="/game/"]'):
        slug = _slug_from_href(a["href"])
        if slug in seen:
            continue
        seen.add(slug)
        title_el = a.select_one('[data-testid="product-title"]')
        img = a.find("img")
        badge = a.select_one('[data-testid="score-badge"]')
        refs.append(
            GameRef(
                slug=slug,
                title=title_el.get_text(strip=True) if title_el else slug.replace("-", " ").title(),
                metascore=_parse_score(badge.get_text(" ", strip=True)) if badge else None,
                image_url=(img.get("src") or img.get("data-src")) if img else None,
            )
        )
    return refs


def _jsonld_game(soup: BeautifulSoup) -> dict:
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(data, dict) and data.get("@type") == "VideoGame":
            return data
    return {}


def parse_game_page(html: str) -> GameDetail:
    soup = BeautifulSoup(html, "lxml")
    ld = _jsonld_game(soup)

    h1 = soup.find("h1")
    title = h1.get_text(strip=True) if h1 else ld.get("name", "")

    dev_el = soup.select_one('[data-testid="hero-summary-developer"]')
    developer = None
    if dev_el:
        developer = re.sub(r"^Developer:\s*", "", dev_el.get_text(strip=True)) or None

    metascore: int | None = None
    userscore: float | None = None
    score_blocks = soup.select('[data-testid="product-score"]')
    for block in score_blocks[:2]:
        header = block.select_one('[data-testid="global-score-header"]')
        value = block.select_one('[data-testid="global-score-value"]')
        if not header or not value:
            continue
        header_text = header.get_text(strip=True).lower()
        value_text = value.get_text(strip=True)
        try:
            if "metascore" in header_text:
                metascore = int(value_text)
            elif "user" in header_text:
                userscore = float(value_text)
        except ValueError:
            continue

    platforms: list[PlatformEntry] = []
    for card in soup.select('[data-testid="all-platforms"] [data-testid="product-score-card"]'):
        icon = card.select_one("span.iconify[title]")
        name = icon.get("title") if icon else None
        score_el = card.select_one(".c-siteReviewScore span")
        if not name:
            continue
        platforms.append(
            PlatformEntry(name=name.strip(), metascore=_parse_score(score_el.get_text(strip=True)) if score_el else None)
        )

    og_image = soup.find("meta", property="og:image")

    video_url = None
    trailer = ld.get("trailer")
    if isinstance(trailer, dict):
        video_url = trailer.get("embedUrl") or trailer.get("contentUrl")

    return GameDetail(
        title=title,
        description=ld.get("description"),
        developer=developer,
        metascore=metascore,
        userscore=userscore,
        image_url=og_image.get("content") if og_image else None,
        video_url=video_url,
        platforms=platforms,
    )


def parse_details_page(html: str) -> DetailsPage:
    soup = BeautifulSoup(html, "lxml")
    result = DetailsPage()

    desc = soup.select_one('[data-testid="product-description"]')
    if desc:
        result.description = re.sub(r"^Description:\s*", "", desc.get_text(" ", strip=True)) or None

    container = soup.select_one('[data-testid="game-details"]')
    if container:
        for section in container.select("span.text-base, span.font-bold"):
            label = section.get_text(strip=True).rstrip(":")
            parent = section.parent
            if label == "Platforms":
                result.platforms = [li.get_text(strip=True) for li in parent.select("ul li")]
            elif label == "Initial Release Date":
                value = parent.select_one(".c-product-details__section__value")
                result.release_date = value.get_text(strip=True) if value else None
            elif label == "Publisher":
                value = parent.select_one(".c-product-details__section__value")
                result.publisher = value.get_text(strip=True) if value else None

    result.genres = [a.get_text(strip=True) for a in soup.select("ul.c-genreList a")]
    return result


def parse_reviews(html: str) -> list[Review]:
    soup = BeautifulSoup(html, "lxml")
    reviews: list[Review] = []
    for card in soup.select('[data-testid="review-card"]'):
        author_el = card.select_one('[data-testid="review-card-author"]')
        header_el = card.select_one('[data-testid="review-card-header"]')
        date_el = card.select_one('[data-testid="review-card-date"]')
        quote_el = card.select_one('[data-testid="review-quote-text"]')
        platform_el = card.select_one('[data-testid="review-platform"]')
        text = quote_el.get_text(" ", strip=True) if quote_el else ""
        if not text:
            continue
        header_text = header_el.get_text(" ", strip=True) if header_el else ""
        reviews.append(
            Review(
                author=author_el.get_text(strip=True) if author_el else "",
                score=_parse_score(header_text),
                date=date_el.get_text(strip=True) if date_el else None,
                text=text,
                platform=platform_el.get_text(strip=True) if platform_el else None,
            )
        )
    return reviews


class MetacriticClient:
    def __init__(
        self,
        base_url: str = "https://www.metacritic.com",
        delay: float = 3.0,
        cache_dir: str | None = None,
        timeout: float = 60.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.delay = delay
        self.cache_dir = cache_dir
        self._last_request = 0.0
        self.client = httpx.Client(
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            },
            follow_redirects=True,
            timeout=timeout,
        )

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> "MetacriticClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _throttle(self) -> None:
        wait = self.delay - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)

    def _cache_path(self, url: str):
        if not self.cache_dir:
            return None
        import hashlib
        import os

        os.makedirs(self.cache_dir, exist_ok=True)
        name = hashlib.sha1(url.encode()).hexdigest() + ".html"
        return os.path.join(self.cache_dir, name)

    def fetch(self, path: str, use_cache: bool = False) -> str:
        url = path if path.startswith("http") else self.base_url + path
        cache_path = self._cache_path(url)
        if use_cache and cache_path and os.path.exists(cache_path):
            with open(cache_path, encoding="utf-8") as f:
                return f.read()

        self._throttle()
        last_exc: Exception | None = None
        for attempt in range(4):
            try:
                resp = self.client.get(url)
                self._last_request = time.monotonic()
                if resp.status_code == 200:
                    if cache_path:
                        with open(cache_path, "w", encoding="utf-8") as f:
                            f.write(resp.text)
                    return resp.text
                if resp.status_code in (403, 429, 503):
                    wait = self.delay * (attempt + 2) * 2
                    log.warning("Metacritic вернул %s для %s, жду %.0fс", resp.status_code, url, wait)
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
            except httpx.HTTPError as exc:
                last_exc = exc
                log.warning("Ошибка запроса %s (попытка %s): %s", url, attempt + 1, exc)
                time.sleep(self.delay * (attempt + 1))
        raise RuntimeError(f"Не удалось получить {url}: {last_exc or 'HTTP error'}")

    def fetch_new_releases(self) -> list[GameRef]:
        return parse_new_releases(self.fetch(NEW_RELEASES_URL))

    def fetch_browse_page(self, page: int) -> list[GameRef]:
        path = BROWSE_NEW_URL if page <= 1 else f"{BROWSE_NEW_URL}?page={page}"
        return parse_browse_page(self.fetch(path))

    def fetch_game(self, slug: str) -> GameDetail:
        return parse_game_page(self.fetch(f"/game/{slug}/"))

    def fetch_details(self, slug: str) -> DetailsPage:
        return parse_details_page(self.fetch(f"/game/{slug}/details/"))

    def fetch_critic_reviews(self, slug: str) -> list[Review]:
        return parse_reviews(self.fetch(f"/game/{slug}/critic-reviews/"))

    def fetch_user_reviews(self, slug: str) -> list[Review]:
        return parse_reviews(self.fetch(f"/game/{slug}/user-reviews/"))
