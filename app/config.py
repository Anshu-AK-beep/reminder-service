import os

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./dev.db")
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
JWT_SECRET = os.getenv("JWT_SECRET", "dev-only-change-me")
MAX_REMINDERS_PER_USER = 50
DISPATCH_BATCH = 500          # reminders claimed per transaction
MAX_DELIVERY_ATTEMPTS = 5
STUCK_AFTER_SECONDS = 300     # re-enqueue 'queued' notifications older than this
