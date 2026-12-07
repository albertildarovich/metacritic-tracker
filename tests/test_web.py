import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal, init_db
from app.main import app
from app.models import Game, PlatformScore


@pytest.fixture()
def client():
    init_db()
    return TestClient(app)


@pytest.fixture()
def seeded_db():
    init_db()
    db = SessionLocal()
    db.query(PlatformScore).delete()
    db.query(Game).delete()
    g1 = Game(
        slug="hades-ii",
        url="https://www.metacritic.com/game/hades-ii/",
        title="Hades II",
        metascore=94,
        userscore=8.9,
        genres="Action RPG, Roguelike",
        developer="Supergiant Games",
    )
    g1.platform_scores = [
        PlatformScore(platform="PC", metascore=94, userscore=8.9),
        PlatformScore(platform="PlayStation 5", metascore=93, userscore=8.9),
    ]
    g2 = Game(
        slug="silksong",
        url="https://www.metacritic.com/game/hollow-knight-silksong/",
        title="Hollow Knight: Silksong",
        metascore=91,
        userscore=9.1,
        genres="Metroidvania",
    )
    g2.platform_scores = [PlatformScore(platform="PC", metascore=91, userscore=9.1)]
    db.add_all([g1, g2])
    db.commit()
    yield db
    db.close()


def test_game_list_empty(client):
    resp = client.get("/")
    assert resp.status_code == 200


def test_game_list_filter_search_sort(client, seeded_db):
    resp = client.get("/")
    assert "Hades II" in resp.text and "Silksong" in resp.text

    resp = client.get("/", params={"q": "hades"})
    assert "Hades II" in resp.text and "Silksong" not in resp.text

    resp = client.get("/", params={"platform": "PlayStation 5"})
    assert "Hades II" in resp.text and "Silksong" not in resp.text

    resp = client.get("/", params={"sort": "metascore", "order": "asc"})
    assert resp.text.index("Silksong") < resp.text.index("Hades II")


def test_game_detail_with_similar(client, seeded_db):
    game = seeded_db.query(Game).filter(Game.slug == "hades-ii").one()
    resp = client.get(f"/games/{game.id}")
    assert resp.status_code == 200
    assert "Hades II" in resp.text
    assert "Похожие игры" in resp.text
    assert "Silksong" in resp.text


def test_game_detail_404(client):
    assert client.get("/games/99999").status_code == 404


def test_status_page(client):
    resp = client.get("/status")
    assert resp.status_code == 200
    assert "Мониторинг" in resp.text
    assert client.get("/status/partial").status_code == 200


def test_api_status(client):
    resp = client.get("/api/status")
    assert resp.status_code == 200
    assert resp.json()["running"] is False


def test_admin_run_starts_pipeline(client, monkeypatch):
    calls = []

    def fake_start(session_factory, trigger):
        calls.append(trigger)
        return True

    monkeypatch.setattr("app.web.routes.start_pipeline_async", fake_start)
    resp = client.post("/admin/run", follow_redirects=False)
    assert resp.status_code == 303
    assert calls == ["manual"]


def test_admin_run_requires_token_when_configured(client, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr("app.web.routes.start_pipeline_async", lambda *a, **kw: True)
    token = get_settings().admin_token
    get_settings().admin_token = "secret"
    try:
        assert client.post("/admin/run").status_code == 403
        assert client.post("/admin/run", params={"token": "wrong"}).status_code == 403
        resp = client.post("/admin/run", params={"token": "secret"}, follow_redirects=False)
        assert resp.status_code == 303
    finally:
        get_settings().admin_token = token


def test_healthz(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_search_escapes_like_wildcards(client, seeded_db):
    # "_" и "%" — литеральные символы, а не wildcard: совпадений нет
    for q in ("_", "%"):
        resp = client.get("/", params={"q": q})
        assert resp.status_code == 200
        assert "Hades II" not in resp.text
        assert "Silksong" not in resp.text
