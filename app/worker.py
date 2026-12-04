from celery import Celery
from . import config
from .db import SessionLocal
from .dispatch import deliver, dispatch_due, requeue_stuck
from .providers import ProviderError

celery = Celery("reminders", broker=config.REDIS_URL, backend=None)
celery.conf.update(
    task_acks_late=True, task_reject_on_worker_lost=True, worker_prefetch_multiplier=4,
    task_routes={"app.worker.send": {"queue": "send"}, "app.worker.tick": {"queue": "tick"},
                 "app.worker.sweep": {"queue": "tick"}},
    beat_schedule={
        "tick": {"task": "app.worker.tick", "schedule": 30.0},   # notify_time has minute resolution
        "sweep": {"task": "app.worker.sweep", "schedule": 300.0},
    },
)


@celery.task(name="app.worker.tick")
def tick():
    """Drain everything currently due, batch by batch."""
    total = 0
    while True:
        with SessionLocal() as db:
            ids = dispatch_due(db)
        for i in ids:
            send.delay(i)
        total += len(ids)
        if len(ids) < config.DISPATCH_BATCH:
            return total


@celery.task(name="app.worker.sweep")
def sweep():
    with SessionLocal() as db:
        for i in requeue_stuck(db):
            send.delay(i)


@celery.task(name="app.worker.send", bind=True, max_retries=config.MAX_DELIVERY_ATTEMPTS)
def send(self, notification_id: int):
    with SessionLocal() as db:
        try:
            return deliver(db, notification_id)
        except ProviderError as e:
            raise self.retry(exc=e, countdown=min(2 ** self.request.retries * 10, 900))
