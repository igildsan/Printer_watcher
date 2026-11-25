import os
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "sqlite:///./pytest-printer-watcher.db")
os.environ.setdefault("APP_ENVIRONMENT", "test")
os.environ.setdefault(
    "APP_ENCRYPTION_KEY", "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
)

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture
def client(db_session, monkeypatch):
    from app.api import routes

    async def no_poll(*_args, **_kwargs):
        return None

    monkeypatch.setattr(routes, "poll_one", no_poll)
    monkeypatch.setattr(routes, "poll_all", no_poll)

    def override_db():
        yield db_session

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def fixture_dir():
    return Path(__file__).parent / "fixtures"
