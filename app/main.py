import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

import jwt
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import config
from .db import Base, engine, get_db, utcnow
from .models import Notification, Payment, Reminder, User
from .schedule import next_occurrence
from .schemas import (PaymentCreate, ReminderCreate, ReminderOut, ReminderPatch, UserCreate)

log = logging.getLogger("api")
app = FastAPI(title="Doppel Reminders", version="1.0")


# ---------- errors: one envelope for everything ----------
def err(status: int, code: str, message: str, details=None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, "details": details}}, status_code=status)


@app.exception_handler(HTTPException)
async def _http(_: Request, e: HTTPException):
    code = e.detail["code"] if isinstance(e.detail, dict) else "HTTP_ERROR"
    msg = e.detail["message"] if isinstance(e.detail, dict) else str(e.detail)
    return err(e.status_code, code, msg)


@app.exception_handler(RequestValidationError)
async def _validation(_: Request, e: RequestValidationError):
    details = [{"field": ".".join(str(p) for p in x["loc"][1:]), "problem": x["msg"]} for x in e.errors()]
    return err(422, "VALIDATION_ERROR", "Request is invalid", details)


@app.exception_handler(Exception)
async def _unhandled(_: Request, e: Exception):
    rid = uuid.uuid4().hex[:12]
    log.exception("unhandled error rid=%s", rid)   # full trace goes to logs, never to the client
    return err(500, "INTERNAL", f"Something went wrong. Reference: {rid}")


def fail(status: int, code: str, message: str):
    return HTTPException(status, {"code": code, "message": message})


# ---------- auth ----------
def current_user_id(authorization: Optional[str] = Header(default=None)) -> int:
    if not authorization or not authorization.startswith("Bearer "):
        raise fail(401, "UNAUTHENTICATED", "Missing bearer token")
    try:
        return int(jwt.decode(authorization[7:], config.JWT_SECRET, algorithms=["HS256"])["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise fail(401, "UNAUTHENTICATED", "Invalid or expired token")


def issue_token(user_id: int) -> str:
    exp = int(datetime.now(timezone.utc).timestamp()) + 3600
    return jwt.encode({"sub": str(user_id), "exp": exp}, config.JWT_SECRET, algorithm="HS256")


def get_owned(db: Session, uid: int, rid: int) -> Reminder:
    r = db.get(Reminder, rid)
    # 404 (not 403) for other people's rows: don't confirm that an id exists
    if r is None or r.user_id != uid or r.deleted_at is not None:
        raise fail(404, "NOT_FOUND", "Reminder not found")
    return r


@app.on_event("startup")
def _init():
    if config.DATABASE_URL.startswith("sqlite"):  # dev convenience; Postgres uses migrations/
        Base.metadata.create_all(engine)


@app.get("/healthz")
def healthz(db: Session = Depends(get_db)):
    db.execute(select(1))
    return {"ok": True}


# ---------- users (signup/OTP is out of scope; this is a dev stub that returns a token) ----------
@app.post("/v1/users", status_code=201)
def create_user(body: UserCreate, db: Session = Depends(get_db)):
    u = User(phone=body.phone, tz=body.tz)
    db.add(u)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise fail(409, "PHONE_EXISTS", "A user with this phone already exists")
    return {"id": u.id, "token": issue_token(u.id)}


# ---------- reminders CRUD ----------
@app.post("/v1/reminders", status_code=201, response_model=ReminderOut)
def create_reminder(body: ReminderCreate, response: Response, db: Session = Depends(get_db),
                    uid: int = Depends(current_user_id),
                    idempotency_key: Optional[str] = Header(default=None, max_length=64)):
    # Double-tap / client retry safety
    if idempotency_key:
        dup = db.scalar(select(Reminder).where(Reminder.user_id == uid, Reminder.idem_key == idempotency_key))
        if dup:
            response.status_code = 200
            return dup
    user = db.get(User, uid)
    if user is None:
        raise fail(401, "UNAUTHENTICATED", "Unknown user")
    live = db.scalar(select(func.count()).select_from(Reminder).where(
        Reminder.user_id == uid, Reminder.deleted_at.is_(None)))
    if live >= config.MAX_REMINDERS_PER_USER:
        raise fail(409, "LIMIT_REACHED", f"Max {config.MAX_REMINDERS_PER_USER} reminders per user")
    tz = body.tz or user.tz
    due, fire = next_occurrence(body.due_day, body.days_before, body.notify_time, tz, utcnow())
    r = Reminder(user_id=uid, idem_key=idempotency_key, tz=tz, next_due_date=due, next_fire_at=fire,
                 **body.model_dump(exclude={"tz"}, mode="python"))
    r.category, r.channel = body.category.value, body.channel.value
    db.add(r)
    try:
        db.commit()
    except IntegrityError:        # concurrent duplicate with same idempotency key
        db.rollback()
        dup = db.scalar(select(Reminder).where(Reminder.user_id == uid, Reminder.idem_key == idempotency_key))
        if dup:
            response.status_code = 200
            return dup
        raise
    return r


@app.get("/v1/reminders")
def list_reminders(db: Session = Depends(get_db), uid: int = Depends(current_user_id),
                   cursor: int = Query(default=0, ge=0), limit: int = Query(default=20, ge=1, le=100)):
    """Keyset pagination (id > cursor): O(limit) at any depth, unlike OFFSET."""
    rows = db.scalars(select(Reminder).where(
        Reminder.user_id == uid, Reminder.deleted_at.is_(None), Reminder.id > cursor
    ).order_by(Reminder.id).limit(limit + 1)).all()
    page, more = rows[:limit], len(rows) > limit
    return {"items": [ReminderOut.model_validate(r) for r in page],
            "next_cursor": page[-1].id if more else None}


@app.get("/v1/reminders/{rid}", response_model=ReminderOut)
def get_reminder(rid: int, db: Session = Depends(get_db), uid: int = Depends(current_user_id)):
    return get_owned(db, uid, rid)


@app.patch("/v1/reminders/{rid}", response_model=ReminderOut)
def patch_reminder(rid: int, body: ReminderPatch, db: Session = Depends(get_db),
                   uid: int = Depends(current_user_id)):
    r = get_owned(db, uid, rid)
    changes = body.model_dump(exclude_unset=True, exclude={"version"})
    for k in ("category", "channel"):
        if changes.get(k) is not None:
            changes[k] = changes[k].value
    # Compare-and-swap on version: two devices editing the same reminder can't silently overwrite.
    merged = {**{c: getattr(r, c) for c in ("due_day", "days_before", "notify_time", "tz")}, **changes}
    sched_changed = any(k in changes for k in ("due_day", "days_before", "notify_time", "tz", "active"))
    extra = {}
    if sched_changed and merged.get("active", r.active) is not False:
        due, fire = next_occurrence(merged["due_day"], merged["days_before"], merged["notify_time"],
                                    merged["tz"], utcnow())
        extra = {"next_due_date": due, "next_fire_at": fire}
    res = db.execute(update(Reminder).where(Reminder.id == rid, Reminder.version == body.version)
                     .values(**changes, **extra, version=Reminder.version + 1, updated_at=utcnow()))
    if res.rowcount == 0:
        db.rollback()
        raise fail(409, "VERSION_CONFLICT", "Reminder was modified elsewhere; refetch and retry")
    db.commit()
    db.refresh(r)
    return r


@app.delete("/v1/reminders/{rid}", status_code=204)
def delete_reminder(rid: int, db: Session = Depends(get_db), uid: int = Depends(current_user_id)):
    r = get_owned(db, uid, rid)   # soft delete keeps notification/payment history intact
    r.deleted_at, r.active = utcnow(), False
    db.commit()
    return Response(status_code=204)


# ---------- "I paid" ----------
@app.post("/v1/reminders/{rid}/payments", response_model=dict)
def mark_paid(rid: int, body: PaymentCreate, response: Response, db: Session = Depends(get_db),
              uid: int = Depends(current_user_id)):
    r = get_owned(db, uid, rid)
    valid = body.due_date == r.next_due_date or db.scalar(select(Notification.id).where(
        Notification.reminder_id == rid, Notification.due_date == body.due_date))
    if not valid:
        raise fail(422, "INVALID_CYCLE", "due_date is not a billing cycle of this reminder")
    existing = db.scalar(select(Payment).where(Payment.reminder_id == rid, Payment.due_date == body.due_date))
    if existing:        # idempotent: tapping "paid" twice is fine
        response.status_code = 200
        return {"id": existing.id, "due_date": str(existing.due_date)}
    p = Payment(reminder_id=rid, due_date=body.due_date, amount_paise=body.amount_paise)
    db.add(p)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        p = db.scalar(select(Payment).where(Payment.reminder_id == rid, Payment.due_date == body.due_date))
    response.status_code = 201
    return {"id": p.id, "due_date": str(p.due_date)}


@app.get("/v1/notifications")
def list_notifications(db: Session = Depends(get_db), uid: int = Depends(current_user_id),
                       cursor: int = Query(default=0, ge=0), limit: int = Query(default=20, ge=1, le=100)):
    rows = db.scalars(select(Notification).where(Notification.user_id == uid, Notification.id > cursor)
                      .order_by(Notification.id).limit(limit + 1)).all()
    page, more = rows[:limit], len(rows) > limit
    return {"items": [{"id": n.id, "reminder_id": n.reminder_id, "title": n.title, "due_date": str(n.due_date),
                       "status": n.status, "sent_at": n.sent_at} for n in page],
            "next_cursor": page[-1].id if more else None}
