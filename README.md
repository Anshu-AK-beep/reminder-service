# Monthly Payment Reminders — design + working implementation

Remind a household about monthly payments (cook, cleaner, driver, dog-walker, rent, electricity) at 1M users.
Stack: **FastAPI · PostgreSQL · Celery + Redis · Docker Compose** (the same stack I've shipped before in EvalOps).

## 1. The one idea that drives the design
Don't schedule 6M cron jobs. **Store the *next* fire time on each reminder row and have a small dispatcher
ask the database "what's due now?"** Scheduling becomes an indexed range query; the reminder row *is* the schedule.

```
API ──► Postgres (reminders.next_fire_at, partial index)
              ▲  claim due rows: FOR UPDATE SKIP LOCKED, batch 500
 beat(30s) ─► tick worker ─► [txn: insert Notification + advance next_fire_at] ─► commit ─► enqueue
                                                                                          │
                       send workers (scale out) ◄──────── Redis queue "send" ◄────────────┘
                          └─► provider (FCM / WhatsApp / SMS) ─► mark sent / retry / failed
 sweeper(5m): re-enqueue 'queued' rows that got orphaned
```

## 2. Data model (CRUD)
- `users(id, phone, tz)`
- `reminders` — one row per payee/bill. `due_day` 1–31, `days_before` 0–7, `notify_time` (local), `tz`,
  `amount_paise` (**nullable**: electricity varies), `next_due_date`, `next_fire_at` (UTC), `version`, soft-delete `deleted_at`.
- `payments(reminder_id, due_date)` unique — the "I paid" record for one billing cycle.
- `notifications(reminder_id, due_date)` unique — one per cycle; status `queued|sent|failed|skipped`.

Money is **integer paise**, never float. Timestamps are UTC; the user's wall-clock intent is kept as (`notify_time`, `tz`).
Delete is **soft** so history stays consistent. Reminder `title` is snapshotted into the notification.

## 3. APIs and the logic behind each
| Endpoint | Behaviour / why |
|---|---|
| `POST /v1/users` | Dev stub: E.164 phone, IANA tz, returns JWT. Real signup = OTP (out of scope). 409 on duplicate phone. |
| `POST /v1/reminders` | Computes first `next_fire_at` server-side. Optional `Idempotency-Key` header → a double-tap returns the same row (200) instead of a duplicate. Cap of 50/user (409). |
| `GET /v1/reminders?cursor=&limit=` | **Keyset** pagination (`id > cursor`): constant cost at any depth. |
| `GET /v1/reminders/{id}` | Ownership enforced; other users' ids return **404** (don't leak existence). |
| `PATCH /v1/reminders/{id}` | Requires `version`; `UPDATE … WHERE version = :v` (compare-and-swap) → **409** if two devices race. Schedule fields change ⇒ `next_fire_at` recomputed. Pausing = `active:false`. |
| `DELETE /v1/reminders/{id}` | Soft delete, 204. |
| `POST /v1/reminders/{id}/payments` | "Mark paid" for a given `due_date`. Idempotent (200 on repeat). If paid **before** the reminder fires, that cycle's notification is **skipped** — no nagging someone who already paid. Rejects a `due_date` that isn't a real cycle (422). |
| `GET /v1/notifications` | History. |

## 4. Scheduling in detail
- `next_occurrence()` (app/schedule.py) is a **pure function** → easy to test. It handles:
  month-end clamping (due day 31 ⇒ Feb 28/29, Apr 30), a reminder window that crosses a month boundary
  (due 2nd, 7 days before ⇒ fires in the previous month), year rollover, and time zones via `zoneinfo` (DST-safe).
- **Claiming:** `SELECT … WHERE active AND next_fire_at <= now ORDER BY next_fire_at LIMIT 500 FOR UPDATE SKIP LOCKED`.
  N dispatcher workers never double-claim and never block each other. Index is **partial** (live rows only).
- **Outbox pattern:** insert the `Notification` and advance `next_fire_at` in the *same transaction*; enqueue to Redis only *after* commit.
  If the process dies in between, the **sweeper** re-enqueues stale `queued` rows. So: at-least-once enqueue,
  and **exactly-once effect** via the unique `(reminder_id, due_date)` + idempotent `deliver()`.
- **Outage behaviour:** next occurrence is computed from `max(now, old_fire)`, so after downtime a user gets **one** late
  reminder, not a backlog.
- **Retries:** exponential backoff (10s, 20s, 40s … capped 15 min), max 5 attempts; non-retryable vendor errors fail immediately;
  every attempt and the last error are stored. Provider receives a `dedupe_key` so a retry can't double-send where the vendor supports it.

## 5. Validations & error handling
- Pydantic at the edge: `due_day` 1–31, `days_before` 0–7, `HH:MM` 24h, real IANA tz, amount 0…₹1 crore (catches typos), enum category/channel,
  trimmed strings, **unknown fields rejected** (a typo like `amout_paise` is a 422, not silently ignored).
- DB constraints as the second line of defence (CHECKs + uniques) — app bugs can't corrupt data.
- One error envelope everywhere: `{"error": {"code", "message", "details"}}`. Stable `code`s (`VALIDATION_ERROR`, `VERSION_CONFLICT`, `LIMIT_REACHED`, …).
- Unhandled exceptions → generic 500 with a reference id; stack trace goes to logs only.

## 6. Services & why
| Service | Why this, not something else |
|---|---|
| **PostgreSQL** | Relational data, transactional claim/advance, `SKIP LOCKED`, partial indexes. A queue-only design can't answer "what's due?" or hold history. |
| **Redis + Celery** | Mature retry/backoff/ack-late, separate queues so a slow SMS vendor can't starve claiming. SQS would be the managed alternative later. |
| **Celery beat (1 instance)** | Only emits a 30s tick; the *work* is idempotent, so a duplicate tick is harmless. |
| **FCM / WhatsApp Business / SMS** | Push is ~free → default. WhatsApp reaches non-app users. SMS (India DLT templates) as paid fallback. Behind one `Provider` interface. |
| **FastAPI** | Typed validation for free, fast to build. Stateless → scale by adding replicas behind a load balancer. |

## 7. Scale to 1M users — back-of-envelope (**assumptions, not measurements**)
- ~6 reminders/user ⇒ ~6M reminder rows; ≈ 6M fires/month ⇒ **≈ 2.3 fires/sec on average**. Rows are tiny; this fits one Postgres primary comfortably.
- The real problem is **bursts**: people pick the 1st/5th and 9:00 AM. Suppose 10% of the month's fires land in one 10-minute window:
  600k / 600s ≈ **1,000 sends/sec**. Handled by (a) batch claiming (500/txn), (b) horizontally scaled `send` workers,
  (c) **jitter** — spread default `notify_time` across a 9:00–9:30 window — and (d) the queue absorbing the spike.
  Vendor rate limits become the bottleneck before our DB does.
- Reads are by `user_id` (indexed). API is stateless. If the primary saturates: add read replicas for GETs →
  partition `notifications` by `due_date` month (drop old partitions instead of DELETE) → hash-shard `reminders` by `user_id`.
- Observability to add: queue depth, *dispatch lag* (`now − next_fire_at` of oldest due row — the SLO), sent/failed rate, vendor latency.

## 8. Run it
```bash
pip install -r requirements.txt && pytest -q          # 30 tests, SQLite
docker compose up --build                              # Postgres + Redis + api + beat + workers
# API docs at http://localhost:8000/docs
```

## 9. What is / isn't verified (honest scope)
- ✅ Verified by the 30 tests: schedule math, CRUD, ownership, validation, idempotency, optimistic concurrency, pagination, dispatch (no duplicates, skip-if-paid, outage), delivery retry/failure, sweeper.
- ⚠️ Tests run on **SQLite**, which ignores `FOR UPDATE SKIP LOCKED`. The Postgres schema, partial index, and the multi-worker claim path
  are written but **not exercised here**; Celery/Redis wiring is also not run end-to-end. Real vendors are a stub (`ConsoleProvider`).
- Not built: real auth/OTP, rate limiting (API gateway), push-token management, i18n, load test.

## 10. Known trade-offs / what I'd do next
- Creating a reminder *after* this month's fire time waits until next month (a "fire now for the current cycle" option is a product call).
- Per-user limit check isn't race-proof (two simultaneous creates could exceed 50 by one) — acceptable; strict version = counter row.
- Next: real FCM provider, escalating "still unpaid" nudge on the due date, dispatch-lag metric + alert, load test with `locust` against Postgres.
