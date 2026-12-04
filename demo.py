import logging
from datetime import timedelta
from app.db import SessionLocal, Base, engine, utcnow
from app.dispatch import dispatch_due, deliver

logging.basicConfig(level=logging.INFO)
Base.metadata.create_all(engine)
with SessionLocal() as db:
    ids = dispatch_due(db, now=utcnow() + timedelta(days=40))
    print("queued notifications:", ids)
    for i in ids:
        print("delivery:", deliver(db, i))
    print("run again (should be empty, no duplicates):",
          dispatch_due(db, now=utcnow() + timedelta(days=40)))