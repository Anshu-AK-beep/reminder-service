-- Hand-written Postgres schema (mirrors app/models.py). The tests run on SQLite; see README "What is / isn't verified".
CREATE TABLE users (
  id BIGSERIAL PRIMARY KEY, phone VARCHAR(16) UNIQUE NOT NULL,
  tz VARCHAR(40) NOT NULL DEFAULT 'Asia/Kolkata', created_at TIMESTAMP NOT NULL DEFAULT now());

CREATE TABLE reminders (
  id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id),
  title VARCHAR(80) NOT NULL, category VARCHAR(20) NOT NULL, payee_name VARCHAR(80),
  amount_paise BIGINT CHECK (amount_paise >= 0),
  due_day INT NOT NULL CHECK (due_day BETWEEN 1 AND 31),
  days_before INT NOT NULL DEFAULT 1 CHECK (days_before BETWEEN 0 AND 7),
  notify_time VARCHAR(5) NOT NULL DEFAULT '09:00', tz VARCHAR(40) NOT NULL,
  channel VARCHAR(10) NOT NULL DEFAULT 'push', active BOOLEAN NOT NULL DEFAULT true,
  deleted_at TIMESTAMP, next_due_date DATE, next_fire_at TIMESTAMP,
  version INT NOT NULL DEFAULT 1, idem_key VARCHAR(64),
  created_at TIMESTAMP NOT NULL DEFAULT now(), updated_at TIMESTAMP NOT NULL DEFAULT now(),
  UNIQUE (user_id, idem_key));
CREATE INDEX ix_reminders_user ON reminders(user_id);
-- Partial index: only live, due-able rows. Paused/deleted reminders cost the dispatcher nothing.
DROP INDEX IF EXISTS ix_reminders_fire;
CREATE INDEX ix_reminders_fire ON reminders(next_fire_at) WHERE active AND deleted_at IS NULL;

CREATE TABLE payments (
  id BIGSERIAL PRIMARY KEY, reminder_id BIGINT NOT NULL REFERENCES reminders(id),
  due_date DATE NOT NULL, amount_paise BIGINT, paid_at TIMESTAMP NOT NULL DEFAULT now(),
  UNIQUE (reminder_id, due_date));

CREATE TABLE notifications (
  id BIGSERIAL PRIMARY KEY, reminder_id BIGINT NOT NULL REFERENCES reminders(id),
  user_id BIGINT NOT NULL, due_date DATE NOT NULL, scheduled_for TIMESTAMP NOT NULL,
  title VARCHAR(80) NOT NULL, channel VARCHAR(10) NOT NULL,
  status VARCHAR(10) NOT NULL DEFAULT 'queued', attempts INT NOT NULL DEFAULT 0,
  last_error VARCHAR(200), sent_at TIMESTAMP, updated_at TIMESTAMP NOT NULL DEFAULT now(),
  UNIQUE (reminder_id, due_date));
CREATE INDEX ix_notifications_user ON notifications(user_id);
CREATE INDEX ix_notifications_stuck ON notifications(updated_at) WHERE status = 'queued';
