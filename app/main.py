import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.db import SessionLocal, init_db
from app.services.pipeline import mark_interrupted_runs
from app.web.routes import router as web_router
from app.workers.scheduler import start_scheduler, stop_scheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    with SessionLocal() as session:
        mark_interrupted_runs(session)
    start_scheduler()
    yield
    stop_scheduler()


app = FastAPI(title="Metacritic Tracker", lifespan=lifespan)
app.include_router(web_router)
