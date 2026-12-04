from datetime import date, datetime
from sqlalchemy import (BigInteger, Boolean, Date, ForeignKey, Index, Integer,
                        String, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column
from .db import Base, UTCDateTime, utcnow

PK = BigInteger().with_variant(Integer, "sqlite")  # sqlite needs INTEGER for autoincrement


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    phone: Mapped[str] = mapped_column(String(16), unique=True)
    tz: Mapped[str] = mapped_column(String(40), default="Asia/Kolkata")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Reminder(Base):
    __tablename__ = "reminders"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(80))
    category: Mapped[str] = mapped_column(String(20))
    payee_name: Mapped[str | None] = mapped_column(String(80))
    amount_paise: Mapped[int | None] = mapped_column(BigInteger)  # nullable: electricity varies
    due_day: Mapped[int] = mapped_column(Integer)                 # 1..31 (clamped to month end)
    days_before: Mapped[int] = mapped_column(Integer, default=1)
    notify_time: Mapped[str] = mapped_column(String(5), default="09:00")  # local HH:MM
    tz: Mapped[str] = mapped_column(String(40))                   # denormalised: no join in hot path
    channel: Mapped[str] = mapped_column(String(10), default="push")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    next_due_date: Mapped[date | None] = mapped_column(Date)
    next_fire_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    version: Mapped[int] = mapped_column(Integer, default=1)      # optimistic concurrency
    idem_key: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        UniqueConstraint("user_id", "idem_key", name="uq_reminder_idem"),
        # Dispatcher's hot query. On Postgres this becomes a PARTIAL index (see migrations/001_init.sql)
        Index("ix_reminders_fire", "next_fire_at"),
    )


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    reminder_id: Mapped[int] = mapped_column(ForeignKey("reminders.id"), index=True)
    due_date: Mapped[date] = mapped_column(Date)
    amount_paise: Mapped[int | None] = mapped_column(BigInteger)
    paid_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    __table_args__ = (UniqueConstraint("reminder_id", "due_date", name="uq_payment_cycle"),)


class Notification(Base):
    """One row per (reminder, billing cycle). The unique key is the idempotency guarantee."""
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(PK, primary_key=True)
    reminder_id: Mapped[int] = mapped_column(ForeignKey("reminders.id"))
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    due_date: Mapped[date] = mapped_column(Date)
    scheduled_for: Mapped[datetime] = mapped_column(UTCDateTime)
    title: Mapped[str] = mapped_column(String(80))      # snapshot: later edits don't rewrite history
    channel: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10), default="queued")  # queued|sent|failed|skipped
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(200))
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
    __table_args__ = (
        UniqueConstraint("reminder_id", "due_date", name="uq_notification_cycle"),
        Index("ix_notifications_status", "status", "updated_at"),
    )
