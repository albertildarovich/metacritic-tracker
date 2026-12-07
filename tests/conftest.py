import os
import tempfile

import pytest

_tmp = tempfile.mkdtemp(prefix="mc_test_")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["OPENROUTER_API_KEY"] = ""
os.environ["YOUTUBE_API_KEY"] = ""


@pytest.fixture(autouse=True)
def fresh_db():
    from app.db import Base, engine

    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
