import pytest

from app.db import SessionLocal, init_db
from app.models import CrawlRun, Game, get_state
from app.scraper.metacritic import DetailsPage, GameDetail, GameRef, PlatformEntry, Review
from app.services import pipeline


class FakeClient:
    def __init__(self, *args, **kwargs):
        self.new_calls = 0
        self.browse_calls = []

    def close(self):
        pass

    def fetch_new_releases(self):
        self.new_calls += 1
        return [GameRef(slug=f"new-{i}", title=f"New Game {i}", metascore=80) for i in range(25)]

    def fetch_browse_page(self, page):
        self.browse_calls.append(page)
        return [GameRef(slug=f"browse-{page}-{i}", title=f"Browse Game {page}-{i}") for i in range(50)]

    def fetch_game(self, slug):
        return GameDetail(
            title=f"Title {slug}",
            description="desc",
            developer="Dev",
            metascore=85,
            userscore=8.5,
            platforms=[PlatformEntry(name="PC", metascore=85)],
        )

    def fetch_details(self, slug):
        return DetailsPage(description="desc", publisher="Pub", release_date="Dec 1, 2026",
                           genres=["RPG"], platforms=["PC"])

    def fetch_critic_reviews(self, slug):
        return [Review(author="IGN", score=90, date="Dec 1, 2026", text="Great", platform="PC")]

    def fetch_user_reviews(self, slug):
        return [Review(author="user1", score=9, date="Dec 1, 2026", text="Nice", platform="PC")]


@pytest.fixture()
def fake_client(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(pipeline, "MetacriticClient", lambda **kw: client)
    monkeypatch.setattr(pipeline, "get_settings", lambda: type(
        "S", (), {
            "metacritic_base_url": "https://www.metacritic.com",
            "request_delay_seconds": 0,
            "cache_dir": None,
            "games_per_run": 20,
        })()
    )
    return client


def test_first_run_of_day_uses_new_releases(fake_client):
    init_db()
    run = pipeline.run_pipeline(SessionLocal, trigger="manual")
    assert run.status == "success"
    assert run.source == "new_releases"
    assert fake_client.new_calls == 1
    assert fake_client.browse_calls == []
    assert run.games_found == 20

    db = SessionLocal()
    assert db.query(Game).count() == 20
    game = db.query(Game).filter(Game.slug == "new-0").one()
    assert game.metascore == 85
    assert game.userscore == 8.5
    assert [p.platform for p in game.platform_scores] == ["PC"]
    db.close()


def test_second_run_uses_browse_and_skips_processed(fake_client):
    init_db()
    pipeline.run_pipeline(SessionLocal, trigger="manual")
    run2 = pipeline.run_pipeline(SessionLocal, trigger="scheduled")
    assert run2.source == "browse"
    assert fake_client.browse_calls == [1]

    db = SessionLocal()
    state = get_state(db)
    assert state.browse_page == 2
    assert db.query(Game).count() == 40
    db.close()


def test_repeated_crawl_updates_existing_games(fake_client):
    init_db()
    db = SessionLocal()
    db.add(Game(slug="new-0", url="u", title="Old Title", metascore=50))
    db.commit()
    db.close()

    run = pipeline.run_pipeline(SessionLocal, trigger="manual")
    assert run.games_created == 19
    assert run.games_updated == 1

    db = SessionLocal()
    game = db.query(Game).filter(Game.slug == "new-0").one()
    assert game.title == "Title new-0"
    assert game.metascore == 85
    db.close()


def test_run_history_recorded(fake_client):
    init_db()
    pipeline.run_pipeline(SessionLocal, trigger="manual")
    db = SessionLocal()
    runs = db.query(CrawlRun).all()
    assert len(runs) == 1
    assert runs[0].status == "success"
    assert runs[0].finished_at is not None
    assert runs[0].log
    db.close()


def test_second_pipeline_run_rejected_while_running():
    init_db()
    db = SessionLocal()
    db.add(CrawlRun(trigger="manual", status="running"))
    db.commit()
    db.close()

    with pytest.raises(pipeline.AlreadyRunningError):
        pipeline.run_pipeline(SessionLocal, trigger="manual")
    assert pipeline.start_pipeline_async(SessionLocal, trigger="manual") is False

    db = SessionLocal()
    assert db.query(CrawlRun).count() == 1
    db.close()


def test_interrupted_runs_marked_on_startup():
    init_db()
    db = SessionLocal()
    db.add(CrawlRun(trigger="scheduled", status="running"))
    db.commit()

    assert pipeline.mark_interrupted_runs(db) == 1

    run = db.query(CrawlRun).one()
    assert run.status == "interrupted"
    assert run.finished_at is not None
    db.close()


def test_similar_games_cached_after_run(fake_client):
    init_db()
    pipeline.run_pipeline(SessionLocal, trigger="manual")

    db = SessionLocal()
    game = db.query(Game).filter(Game.slug == "new-0").one()
    assert len(game.similar) == 5
    ids = {entry["id"] for entry in game.similar}
    assert game.id not in ids
    assert len(ids) == 5
    db.close()
