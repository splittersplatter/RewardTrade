import os
from math import isfinite

from celery import Celery
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.orders import expire_due

celery = Celery(
    "rewardtrade", broker=os.environ.get("REDIS_URL", "redis://localhost:6379/0")
)
expiry_interval = float(os.environ.get("ORDER_EXPIRY_INTERVAL_SECONDS", "5"))
if not isfinite(expiry_interval) or expiry_interval <= 0:
    raise ValueError("ORDER_EXPIRY_INTERVAL_SECONDS must be positive and finite")
matching_interval = float(os.environ.get("MATCHING_INTERVAL_SECONDS", "1"))
if not isfinite(matching_interval) or matching_interval <= 0:
    raise ValueError("MATCHING_INTERVAL_SECONDS must be positive and finite")
celery.conf.broker_connection_retry_on_startup = True
celery.conf.beat_schedule = {
    "expire-orders": {
        "task": "app.tasks.expire_orders",
        "schedule": expiry_interval,
    },
    "match-orders": {
        "task": "app.tasks.match_orders",
        "schedule": matching_interval,
        "options": {"expires": max(5, matching_interval * 2)},
    },
}


def process_expired(engine, limit=100):
    count = 0
    for _ in range(limit):
        with Session(engine) as session, session.begin():
            if not expire_due(session):
                break
            count += 1
    return count


@celery.task(name="app.tasks.expire_orders")
def expire_orders():
    engine = create_engine(
        os.environ.get(
            "DATABASE_URL",
            "postgresql+psycopg://postgres:password@localhost:5432/rewardtrade",
        ),
        pool_pre_ping=True,
    )
    try:
        return process_expired(engine)
    finally:
        engine.dispose()


@celery.task(name="app.tasks.match_orders")
def match_orders():
    from app.batches import run_batch

    engine = create_engine(
        os.environ.get(
            "DATABASE_URL",
            "postgresql+psycopg://postgres:password@localhost:5432/rewardtrade",
        ),
        pool_pre_ping=True,
    )
    try:
        return run_batch(engine)
    finally:
        engine.dispose()


@celery.task(name="app.tasks.run_demo_workload")
def run_demo_workload(run_id):
    from app.workloads import _finish, process_run

    engine = create_engine(
        os.environ.get(
            "DATABASE_URL",
            "postgresql+psycopg://postgres:password@localhost:5432/rewardtrade",
        ),
        pool_pre_ping=True,
    )
    try:
        if os.environ.get("DEMO_MODE", "false").lower() != "true":
            _finish(engine, run_id, "FAILED", {"error": "Demo mode is disabled."})
            return
        process_run(engine, run_id)
    finally:
        engine.dispose()
