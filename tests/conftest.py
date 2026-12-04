import os
os.environ["DATABASE_URL"] = "sqlite://"
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app import db as dbmod
from app.db import Base, make_engine
from app.main import app, get_db


@pytest.fixture()
def engine():
    e = make_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(e)
    return e


@pytest.fixture()
def Session(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture()
def client(Session):
    def _get_db():
        s = Session()
        try:
            yield s
        finally:
            s.close()
    app.dependency_overrides[get_db] = _get_db
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


@pytest.fixture()
def auth(client):
    r = client.post("/v1/users", json={"phone": "+919876543210"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def make_other_user(client):
    r = client.post("/v1/users", json={"phone": "+919000000001"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


BODY = {"title": "Cook salary", "category": "cook", "due_day": 5, "days_before": 1,
        "amount_paise": 800000, "notify_time": "09:00"}
