from tests.conftest import BODY, make_other_user


def test_crud_happy_path(client, auth):
    r = client.post("/v1/reminders", json=BODY, headers=auth)
    assert r.status_code == 201 and r.json()["next_fire_at"] and r.json()["version"] == 1
    rid = r.json()["id"]
    assert client.get(f"/v1/reminders/{rid}", headers=auth).json()["title"] == "Cook salary"
    p = client.patch(f"/v1/reminders/{rid}", json={"version": 1, "due_day": 10}, headers=auth)
    assert p.status_code == 200 and p.json()["due_day"] == 10 and p.json()["version"] == 2
    assert client.delete(f"/v1/reminders/{rid}", headers=auth).status_code == 204
    assert client.get(f"/v1/reminders/{rid}", headers=auth).status_code == 404


def test_requires_auth(client):
    assert client.get("/v1/reminders").status_code == 401
    assert client.get("/v1/reminders", headers={"Authorization": "Bearer junk"}).status_code == 401


def test_cannot_touch_other_users_reminder(client, auth):
    rid = client.post("/v1/reminders", json=BODY, headers=auth).json()["id"]
    other = make_other_user(client)
    assert client.get(f"/v1/reminders/{rid}", headers=other).status_code == 404
    assert client.delete(f"/v1/reminders/{rid}", headers=other).status_code == 404
    assert client.get("/v1/reminders", headers=other).json()["items"] == []


def test_validation_errors(client, auth):
    bad = [{**BODY, "due_day": 32}, {**BODY, "due_day": 0}, {**BODY, "notify_time": "25:00"},
           {**BODY, "amount_paise": -5}, {**BODY, "category": "pet"}, {**BODY, "tz": "Mars/Base"},
           {**BODY, "days_before": 8}, {**BODY, "title": "  "}, {**BODY, "amout_paise": 1}]
    for b in bad:
        r = client.post("/v1/reminders", json=b, headers=auth)
        assert r.status_code == 422, b
        assert r.json()["error"]["code"] == "VALIDATION_ERROR" and r.json()["error"]["details"]


def test_bad_phone_and_duplicate_phone(client):
    assert client.post("/v1/users", json={"phone": "98765"}).status_code == 422
    assert client.post("/v1/users", json={"phone": "+919111111111"}).status_code == 201
    assert client.post("/v1/users", json={"phone": "+919111111111"}).status_code == 409


def test_optimistic_concurrency(client, auth):
    rid = client.post("/v1/reminders", json=BODY, headers=auth).json()["id"]
    assert client.patch(f"/v1/reminders/{rid}", json={"version": 1, "title": "A"}, headers=auth).status_code == 200
    stale = client.patch(f"/v1/reminders/{rid}", json={"version": 1, "title": "B"}, headers=auth)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "VERSION_CONFLICT"


def test_idempotency_key_prevents_duplicates(client, auth):
    h = {**auth, "Idempotency-Key": "abc-123"}
    a = client.post("/v1/reminders", json=BODY, headers=h)
    b = client.post("/v1/reminders", json=BODY, headers=h)
    assert a.status_code == 201 and b.status_code == 200 and a.json()["id"] == b.json()["id"]
    assert len(client.get("/v1/reminders", headers=auth).json()["items"]) == 1


def test_per_user_limit(client, auth, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "MAX_REMINDERS_PER_USER", 2)
    for _ in range(2):
        assert client.post("/v1/reminders", json=BODY, headers=auth).status_code == 201
    r = client.post("/v1/reminders", json=BODY, headers=auth)
    assert r.status_code == 409 and r.json()["error"]["code"] == "LIMIT_REACHED"


def test_keyset_pagination(client, auth):
    for i in range(5):
        client.post("/v1/reminders", json={**BODY, "title": f"r{i}"}, headers=auth)
    p1 = client.get("/v1/reminders?limit=2", headers=auth).json()
    p2 = client.get(f"/v1/reminders?limit=2&cursor={p1['next_cursor']}", headers=auth).json()
    p3 = client.get(f"/v1/reminders?limit=2&cursor={p2['next_cursor']}", headers=auth).json()
    titles = [x["title"] for p in (p1, p2, p3) for x in p["items"]]
    assert titles == [f"r{i}" for i in range(5)] and p3["next_cursor"] is None


def test_variable_amount_allowed_for_electricity(client, auth):
    b = {"title": "Electricity", "category": "electricity", "due_day": 12}
    assert client.post("/v1/reminders", json=b, headers=auth).json()["amount_paise"] is None


def test_unhandled_error_is_sanitised(client, auth, monkeypatch):
    import app.main as m
    monkeypatch.setattr(m, "next_occurrence", lambda *a, **k: 1 / 0)
    r = client.post("/v1/reminders", json=BODY, headers=auth)
    assert r.status_code == 500 and "division" not in r.text and "Reference" in r.json()["error"]["message"]
