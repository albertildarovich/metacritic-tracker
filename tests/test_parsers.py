import os

import pytest

from app.scraper.metacritic import (
    parse_browse_page,
    parse_details_page,
    parse_game_page,
    parse_new_releases,
    parse_reviews,
)

FIXTURES = os.path.join(os.path.dirname(__file__), "..", "app", "scraper", "fixtures")


def load(name: str) -> str:
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as f:
        return f.read()


def test_new_releases_gives_20_games():
    refs = parse_new_releases(load("game_hub.html"))
    assert len(refs) == 20
    first = refs[0]
    assert first.slug == "petit-planet"
    assert first.title == "Petit Planet"
    assert first.metascore == 80
    assert first.image_url and first.image_url.startswith("http")
    slugs = [r.slug for r in refs]
    assert len(set(slugs)) == 20


def test_browse_page_gives_game_cards():
    refs = parse_browse_page(load("browse_new.html"))
    assert len(refs) >= 40
    for ref in refs[:10]:
        assert ref.slug
        assert ref.title


def test_game_page():
    detail = parse_game_page(load("game_page.html"))
    assert detail.title == "Clair Obscur: Expedition 33"
    assert detail.developer == "Sandfall Interactive"
    assert detail.metascore == 92
    assert detail.userscore == pytest.approx(9.4)
    assert detail.description and "Paintress" in detail.description
    assert detail.image_url and detail.image_url.startswith("http")
    assert detail.video_url and detail.video_url.startswith("http")
    names = {p.name for p in detail.platforms}
    assert {"PlayStation 5", "Xbox Series X", "PC"} <= names
    ps5 = next(p for p in detail.platforms if p.name == "PlayStation 5")
    assert ps5.metascore == 92


def test_details_page():
    details = parse_details_page(load("game_details.html"))
    assert details.description and "Paintress" in details.description
    assert details.publisher == "Kepler Interactive"
    assert details.release_date == "Apr 24, 2025"
    assert "JRPG" in details.genres
    assert set(details.platforms) == {"Xbox Series X", "PC", "PlayStation 5"}


def test_critic_reviews():
    reviews = parse_reviews(load("critic_reviews.html"))
    assert len(reviews) == 10
    first = reviews[0]
    assert first.author == "4P.de"
    assert first.score == 100
    assert first.date == "Apr 23, 2025"
    assert "turn based RPGs" in first.text
    assert first.platform == "PlayStation 5"


def test_user_reviews():
    reviews = parse_reviews(load("user_reviews.html"))
    assert len(reviews) >= 30
    first = reviews[0]
    assert first.author
    assert first.score is not None and 0 <= first.score <= 10
    assert first.text
