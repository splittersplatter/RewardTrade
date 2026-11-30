"""Persisted synthetic benchmarks and explicitly scoped funded load runs."""

import math
import os
import secrets
import time
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from werkzeug.security import generate_password_hash

from algorithm.matching import MatchingCancelled
from app.benchmarks import compare
from app.demo import issue
from app.exchange import ExchangeError
from app.models import (
    Account,
    Batch,
    BenchmarkRun,
    Currency,
    LoadRunOrder,
    Order,
    OrderFill,
    User,
)
from app.orders import OPEN, place


def validate_config(data, presets):
    if not isinstance(data, dict):
        raise ExchangeError("JSON object required")
    mode = data.get("mode")

    def integer(name, default, low, high):
        value = data.get(name, default)
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or not low <= value <= high
        ):
            raise ExchangeError(f"{name} must be an integer from {low} to {high}")
        return value

    if mode == "synthetic":
        return {
            "mode": mode,
            "seed": integer("seed", 42, 0, 2**32 - 1),
            "currencies": integer("currencies", 4, 2, 20),
            "orders": integer("orders", 30, 1, 1000),
            "max_points": integer("max_points", 100, 1, 10000),
        }
    if mode == "funded":
        rate = data.get("orders_per_second", 1)
        amount = data.get("amount", presets[0])
        if (
            isinstance(rate, bool)
            or not isinstance(rate, (int, float))
            or not math.isfinite(rate)
            or not 0.1 <= rate <= 20
        ):
            raise ExchangeError("orders_per_second must be between 0.1 and 20")
        if not isinstance(amount, str) or amount not in presets:
            raise ExchangeError("amount must be a configured faucet preset")
        return {
            "mode": mode,
            "orders": integer("orders", 9, 1, 200),
            "orders_per_second": rate,
            "amount": amount,
        }
    raise ExchangeError("mode must be synthetic or funded")


def _claim(engine, run_id):
    with Session(engine) as session, session.begin():
        run = session.scalar(
            select(BenchmarkRun).where(BenchmarkRun.id == run_id).with_for_update()
        )
        if run is None or run.status != "PENDING":
            return None
        run.status = "RUNNING"
        return dict(run.configuration)


def _cancel_checker(engine, run_id):
    last, canceled = 0.0, False

    def check():
        nonlocal last, canceled
        now = time.monotonic()
        if not canceled and now - last >= 0.2:
            with Session(engine) as session:
                status = session.scalar(
                    select(BenchmarkRun.status).where(BenchmarkRun.id == run_id)
                )
            canceled = status in (None, "CANCEL_REQUESTED", "CANCELED")
            last = now
        return canceled

    return check


def _finish(engine, run_id, status, result=None):
    with Session(engine) as session, session.begin():
        run = session.scalar(
            select(BenchmarkRun).where(BenchmarkRun.id == run_id).with_for_update()
        )
        if run is None:
            return
        if run.status in ("CANCEL_REQUESTED", "CANCELED"):
            status = "CANCELED"
        run.status = status
        if result is not None:
            run.result = result
        run.finished_at = datetime.now(timezone.utc)


def _run_synthetic(engine, run_id, config, cancel):
    partial = []

    def publish(item, fingerprint):
        partial.append(item)
        with Session(engine) as session, session.begin():
            run = session.scalar(
                select(BenchmarkRun).where(BenchmarkRun.id == run_id).with_for_update()
            )
            if run.status == "CANCEL_REQUESTED":
                raise MatchingCancelled()
            run.result = {"fingerprint": fingerprint, "results": list(partial)}

    result = compare(config, cancel=cancel, on_result=publish)
    _finish(engine, run_id, "COMPLETED", result)


def _run_funded(engine, run_id, config, cancel):
    with Session(engine) as session:
        currencies = list(
            session.scalars(select(Currency.code).order_by(Currency.code))
        )
    if len(currencies) < 2:
        raise ValueError("at least two currencies are required")
    start = time.monotonic()
    for ordinal in range(config["orders"]):
        while True:
            if cancel():
                raise MatchingCancelled()
            remaining = start + ordinal / config["orders_per_second"] - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(remaining, 0.1))
        source = currencies[ordinal % len(currencies)]
        destination = currencies[(ordinal + 1) % len(currencies)]
        password_hash = generate_password_hash(secrets.token_urlsafe(32))
        with Session(engine) as session, session.begin():
            run = session.scalar(
                select(BenchmarkRun).where(BenchmarkRun.id == run_id).with_for_update()
            )
            if run.status != "RUNNING":
                raise MatchingCancelled()
            user = User(
                email=f"load-{run_id}-{ordinal}@demo.invalid",
                password_hash=password_hash,
            )
            session.add(user)
            session.flush()
            for currency in currencies:
                session.add(
                    Account(
                        owner_type="USER",
                        owner_key=f"user:{user.id}",
                        user_id=user.id,
                        currency_code=currency,
                        available=Decimal(0),
                        reserved=Decimal(0),
                    )
                )
            session.flush()
            issue(session, user.id, source, Decimal(config["amount"]))
            order, _ = place(
                session,
                user.id,
                source,
                destination,
                Decimal(config["amount"]),
                f"load-{run_id}-{ordinal}",
                int(os.environ.get("ORDER_TTL_SECONDS", "86400")),
            )
            session.add(LoadRunOrder(run_id=run_id, order_id=order.id, ordinal=ordinal))
            run.result = {
                "generated": ordinal + 1,
                "elapsed_seconds": time.monotonic() - start,
            }
    _finish(engine, run_id, "COMPLETED")


def process_run(engine, run_id):
    config = _claim(engine, run_id)
    if config is None:
        return
    cancel = _cancel_checker(engine, run_id)
    try:
        if config["mode"] == "synthetic":
            _run_synthetic(engine, run_id, config, cancel)
        else:
            _run_funded(engine, run_id, config, cancel)
    except MatchingCancelled:
        _finish(engine, run_id, "CANCELED")
    except Exception:
        # Detailed traceback belongs in worker logs; avoid exposing infrastructure data.
        import logging

        logging.getLogger(__name__).exception("Demo workload %s failed", run_id)
        with Session(engine) as session:
            run = session.get(BenchmarkRun, run_id)
            partial = dict(run.result or {})
        partial["error"] = "Workload failed; see worker logs."
        _finish(engine, run_id, "FAILED", partial)


def render(session, run):
    result = {
        "id": run.id,
        "status": run.status,
        "configuration": run.configuration,
        "result": run.result,
        "created_at": run.created_at.isoformat(),
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }
    if run.configuration.get("mode") == "funded":
        rows = session.execute(
            select(LoadRunOrder.ordinal, Order)
            .join(Order, Order.id == LoadRunOrder.order_id)
            .where(LoadRunOrder.run_id == run.id)
            .order_by(LoadRunOrder.ordinal)
        ).all()
        orders = [
            {
                "ordinal": ordinal,
                "id": order.id,
                "source": order.source_currency,
                "destination": order.destination_currency,
                "offered": format(order.offered, "f"),
                "remaining": format(order.remaining, "f"),
                "status": order.status,
                "fills": session.scalar(
                    select(func.count(OrderFill.id)).where(
                        OrderFill.order_id == order.id
                    )
                ),
            }
            for ordinal, order in rows
        ]
        latest = session.scalar(select(Batch).order_by(Batch.id.desc()).limit(1))
        result["funded"] = {
            "orders": orders,
            "generated": len(orders),
            "filled": sum(item["status"] == "FILLED" for item in orders),
            "partial": sum(item["status"] == "PARTIALLY_FILLED" for item in orders),
            "fills": sum(item["fills"] for item in orders),
            "queue_depth": session.scalar(
                select(func.count(Order.id)).where(
                    Order.status.in_(OPEN), Order.expires_at > func.now()
                )
            ),
            "latest_batch_duration_seconds": (
                (latest.finished_at or datetime.now(timezone.utc)) - latest.started_at
            ).total_seconds()
            if latest
            else None,
        }
    return result
