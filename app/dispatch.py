from datetime import timedelta
from sqlalchemy import select
from sqlalchemy.orm import Session
from . import config
from .db import utcnow
from .models import Notification, Payment, Reminder
from .providers import ProviderError, get_provider
from .schedule import next_occurrence


def dispatch_due(db: Session, now=None, batch: int = config.DISPATCH_BATCH) -> list[int]:
    """Claim due reminders, write one Notification per cycle, advance each reminder.
    All in ONE transaction (outbox pattern); enqueueing to Celery happens after commit
    by the caller. FOR UPDATE SKIP LOCKED lets many workers run this concurrently
    without double-claiming or blocking each other."""
    now = now or utcnow()
    rows = db.execute(
        select(Reminder)
        .where(Reminder.active.is_(True), Reminder.deleted_at.is_(None),
               Reminder.next_fire_at <= now)
        .order_by(Reminder.next_fire_at).limit(batch)
        .with_for_update(skip_locked=True)
    ).scalars().all()

    to_send: list[int] = []
    for r in rows:
        already = db.scalar(select(Notification.id).where(
            Notification.reminder_id == r.id, Notification.due_date == r.next_due_date))
        if already is None:
            paid = db.scalar(select(Payment.id).where(
                Payment.reminder_id == r.id, Payment.due_date == r.next_due_date))
            n = Notification(reminder_id=r.id, user_id=r.user_id, due_date=r.next_due_date,
                             scheduled_for=r.next_fire_at, title=r.title, channel=r.channel,
                             status="skipped" if paid else "queued")
            db.add(n)
            db.flush()
            if not paid:
                to_send.append(n.id)
        # Advance from max(now, old fire): a long outage sends ONE late reminder, not a backlog.
        r.next_due_date, r.next_fire_at = next_occurrence(
            r.due_day, r.days_before, r.notify_time, r.tz, max(now, r.next_fire_at))
    db.commit()
    return to_send


def requeue_stuck(db: Session, now=None) -> list[int]:
    """Safety net for 'committed but crashed before enqueue' or lost broker messages."""
    now = now or utcnow()
    cutoff = now - timedelta(seconds=config.STUCK_AFTER_SECONDS)
    return list(db.scalars(select(Notification.id).where(
        Notification.status == "queued", Notification.updated_at < cutoff).limit(1000)))


def deliver(db: Session, notification_id: int, provider=None) -> str:
    """Idempotent: safe to call twice. Raises ProviderError only when a retry is wanted."""
    n = db.get(Notification, notification_id, with_for_update=True)
    if n is None or n.status != "queued":
        return n.status if n else "missing"
    provider = provider or get_provider(n.channel)
    n.attempts += 1
    try:
        provider.send(user_id=n.user_id, channel=n.channel,
                      text=f"Reminder: {n.title} is due on {n.due_date:%d %b}",
                      dedupe_key=f"n{n.id}")
    except ProviderError as e:
        n.last_error = str(e)[:200]
        if e.retryable and n.attempts < config.MAX_DELIVERY_ATTEMPTS:
            db.commit()
            raise
        n.status = "failed"
        db.commit()
        return "failed"
    n.status, n.sent_at, n.last_error = "sent", utcnow(), None
    db.commit()
    return "sent"
