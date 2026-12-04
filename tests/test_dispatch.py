from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy import func, select
from app.dispatch import deliver, dispatch_due, requeue_stuck
from app.models import Notification, Reminder
from app.providers import Provider, ProviderError
from tests.conftest import BODY


def _make(client, auth):
    r = client.post("/v1/reminders", json=BODY, headers=auth).json()
    return r["id"], datetime.fromisoformat(r["next_fire_at"].replace("Z", "+00:00")), r["next_due_date"]


def test_not_due_yet_does_nothing(client, auth, Session):
    rid, fire, _ = _make(client, auth)
    with Session() as db:
        assert dispatch_due(db, now=fire - timedelta(minutes=1)) == []


def test_due_creates_one_notification_and_advances(client, auth, Session):
    rid, fire, _ = _make(client, auth)
    with Session() as db:
        ids = dispatch_due(db, now=fire + timedelta(seconds=5))
        assert len(ids) == 1
        r = db.get(Reminder, rid)
        assert r.next_fire_at > fire                       # moved to next month
        # running again immediately must NOT create a duplicate
        assert dispatch_due(db, now=fire + timedelta(seconds=6)) == []
        assert db.scalar(select(func.count()).select_from(Notification)) == 1


def test_paid_cycle_is_skipped(client, auth, Session):
    rid, fire, due = _make(client, auth)
    assert client.post(f"/v1/reminders/{rid}/payments", json={"due_date": due}, headers=auth).status_code == 201
    with Session() as db:
        assert dispatch_due(db, now=fire + timedelta(seconds=5)) == []
        assert db.scalars(select(Notification.status)).one() == "skipped"


def test_mark_paid_is_idempotent_and_validates_cycle(client, auth):
    rid, _, due = _make(client, auth)
    assert client.post(f"/v1/reminders/{rid}/payments", json={"due_date": due}, headers=auth).status_code == 201
    assert client.post(f"/v1/reminders/{rid}/payments", json={"due_date": due}, headers=auth).status_code == 200
    bad = client.post(f"/v1/reminders/{rid}/payments", json={"due_date": "1999-01-01"}, headers=auth)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "INVALID_CYCLE"


def test_deleted_and_paused_reminders_do_not_fire(client, auth, Session):
    rid, fire, _ = _make(client, auth)
    client.patch(f"/v1/reminders/{rid}", json={"version": 1, "active": False}, headers=auth)
    with Session() as db:
        assert dispatch_due(db, now=fire + timedelta(days=1)) == []


def test_long_outage_sends_one_late_reminder_not_a_backlog(client, auth, Session):
    rid, fire, _ = _make(client, auth)
    with Session() as db:
        now = fire + timedelta(days=90)
        assert len(dispatch_due(db, now=now)) == 1
        assert db.get(Reminder, rid).next_fire_at > now


def test_batch_limit_drains_over_multiple_calls(client, Session):
    for i in range(5):
        h = {"Authorization": "Bearer " + client.post("/v1/users", json={"phone": f"+9190000010{i:02d}"}).json()["token"]}
        client.post("/v1/reminders", json=BODY, headers=h)
    with Session() as db:
        now = datetime.now(timezone.utc) + timedelta(days=40)
        got = len(dispatch_due(db, now=now, batch=2)) + len(dispatch_due(db, now=now, batch=2)) \
            + len(dispatch_due(db, now=now, batch=2))
        assert got == 5


class Flaky(Provider):
    def __init__(self, fails, retryable=True): self.fails, self.retryable, self.calls = fails, retryable, 0
    def send(self, **kw):
        self.calls += 1
        if self.calls <= self.fails:
            raise ProviderError("vendor 503", retryable=self.retryable)


def _queued(client, auth, Session):
    rid, fire, _ = _make(client, auth)
    with Session() as db:
        return dispatch_due(db, now=fire + timedelta(seconds=1))[0]


def test_delivery_success_and_idempotent(client, auth, Session):
    nid = _queued(client, auth, Session)
    p = Flaky(0)
    with Session() as db:
        assert deliver(db, nid, p) == "sent"
        assert deliver(db, nid, p) == "sent"       # second call is a no-op
    assert p.calls == 1


def test_retry_then_success(client, auth, Session):
    nid = _queued(client, auth, Session)
    p = Flaky(2)
    with Session() as db:
        for _ in range(2):
            with pytest.raises(ProviderError):
                deliver(db, nid, p)
        assert deliver(db, nid, p) == "sent"
        assert db.get(Notification, nid).attempts == 3


def test_permanent_failure_marked_failed_without_retry(client, auth, Session):
    nid = _queued(client, auth, Session)
    with Session() as db:
        assert deliver(db, nid, Flaky(99, retryable=False)) == "failed"


def test_retries_exhausted_marks_failed(client, auth, Session):
    nid = _queued(client, auth, Session)
    p = Flaky(99)
    with Session() as db:
        for _ in range(4):
            with pytest.raises(ProviderError):
                deliver(db, nid, p)
        assert deliver(db, nid, p) == "failed"


def test_sweeper_recovers_orphaned_queue_rows(client, auth, Session):
    nid = _queued(client, auth, Session)
    with Session() as db:
        assert requeue_stuck(db) == []                                   # fresh: leave alone
        later = datetime.now(timezone.utc) + timedelta(minutes=10)
        assert requeue_stuck(db, now=later) == [nid]                     # orphaned: recovered
