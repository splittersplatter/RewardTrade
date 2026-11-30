"""Batch snapshotting and atomic cycle settlement on PostgreSQL."""

import logging
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from fractions import Fraction

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from algorithm.matching import (
    Order as FlowOrder,
    capacities,
    fallback_cycle,
    settle_selected,
)
from app.exchange import latest_version
from app.models import (
    Account,
    ActivityEvent,
    Batch,
    BatchOrder,
    BatchSelection,
    CycleExecution,
    LedgerEntry,
    LedgerTransaction,
    Order,
    OrderFill,
    ReferenceValue,
    Reservation,
)
from app.orders import OPEN

LOG = logging.getLogger(__name__)
TICKS = 100_000_000
LOCK_KEY = 0x52545744
MAX_BALANCE = Decimal("99999999999999999999.99999999")


class StalePlan(Exception):
    pass


def _ticks(amount):
    value = Fraction(amount) * TICKS
    if value.denominator != 1:
        raise ValueError("amount is not an exact point tick")
    return value.numerator


def _points(ticks):
    with localcontext() as context:
        context.prec = 80
        return Decimal(ticks) / TICKS


def capture(engine):
    # One repeatable-read snapshot defines both the rate version and eligible IDs.
    with engine.connect().execution_options(
        isolation_level="REPEATABLE READ"
    ) as connection:
        with Session(connection) as session, session.begin():
            eligible = session.scalars(
                select(Order)
                .where(
                    Order.status.in_(OPEN),
                    Order.remaining > 0,
                    Order.expires_at > func.now(),
                )
                .order_by(Order.created_at, Order.id)
            ).all()
            if not eligible:
                return None
            version = latest_version(session)
            batch = Batch(reference_version_id=version.id, status="RUNNING")
            session.add(batch)
            session.flush()
            for order in eligible:
                session.add(
                    BatchOrder(
                        batch_id=batch.id,
                        order_id=order.id,
                        captured_remaining=order.remaining,
                        remaining=order.remaining,
                    )
                )
            batch_id = batch.id
    return batch_id


def plan_input(engine, batch_id):
    with Session(engine) as session:
        batch = session.get(Batch, batch_id)
        values = {
            v.currency_code: Fraction(v.value)
            for v in session.scalars(
                select(ReferenceValue).where(
                    ReferenceValue.version_id == batch.reference_version_id
                )
            )
        }
        rows = session.execute(
            select(Order, BatchOrder, Reservation)
            .join(BatchOrder, BatchOrder.order_id == Order.id)
            .join(Reservation, Reservation.order_id == Order.id)
            .where(
                BatchOrder.batch_id == batch_id,
                BatchOrder.remaining > 0,
                Order.status.in_(OPEN),
                Order.expires_at > func.now(),
            )
            .order_by(Order.created_at, Order.id)
        ).all()
        orders = []
        for position, (order, snap, reservation) in enumerate(rows):
            amount = min(order.remaining, snap.remaining, reservation.remaining)
            if amount > 0:
                orders.append(
                    FlowOrder(
                        str(order.id),
                        order.source_currency,
                        order.destination_currency,
                        _ticks(amount),
                        position,
                    )
                )
        return orders, values


def settle_cycle(session, batch_id, path, flow, legs, values, selection_id=None):
    ids = sorted({int(order_id) for order_id, _ in legs})
    if len(ids) != len(legs) or len(path) < 2:
        raise StalePlan("invalid cycle allocation")
    locked = session.scalars(
        select(Order).where(Order.id.in_(ids)).order_by(Order.id).with_for_update()
    ).all()
    if len(locked) != len(ids):
        raise StalePlan("order disappeared")
    orders = {item.id: item for item in locked}
    reservations = {
        r.order_id: r
        for r in session.scalars(
            select(Reservation)
            .where(Reservation.order_id.in_(ids))
            .order_by(Reservation.order_id)
            .with_for_update()
        ).all()
    }
    snapshots = {
        s.order_id: s
        for s in session.scalars(
            select(BatchOrder)
            .where(BatchOrder.batch_id == batch_id, BatchOrder.order_id.in_(ids))
            .order_by(BatchOrder.order_id)
            .with_for_update()
        ).all()
    }
    now = session.scalar(select(func.now()))
    if len(reservations) != len(ids) or len(snapshots) != len(ids):
        raise StalePlan("reservation or snapshot disappeared")
    amounts = []
    for order_id, ticks in legs:
        order = orders[int(order_id)]
        reservation, snapshot = reservations[order.id], snapshots[order.id]
        destination_ticks = (
            Fraction(ticks)
            * values[order.source_currency]
            / values[order.destination_currency]
        )
        if ticks <= 0 or destination_ticks.denominator != 1:
            raise StalePlan("individual fill is not representable")
        source_amount, destination_amount = (
            _points(ticks),
            _points(destination_ticks.numerator),
        )
        if (
            order.status not in OPEN
            or order.expires_at <= now
            or order.remaining < source_amount
            or reservation.remaining < source_amount
            or snapshot.remaining < source_amount
        ):
            raise StalePlan("order changed since planning")
        amounts.append(
            (order, reservation, snapshot, source_amount, destination_amount)
        )
    # Resolve all accounts before locking, then acquire locks in numeric order.
    destination_keys = {
        (order.user_id, order.destination_currency) for order, _, _, _, _ in amounts
    }
    user_ids = {key[0] for key in destination_keys}
    destination_rows = session.execute(
        select(Account.user_id, Account.currency_code, Account.id).where(
            Account.user_id.in_(user_ids)
        )
    ).all()
    destinations = {
        (user_id, currency): account_id
        for user_id, currency, account_id in destination_rows
        if (user_id, currency) in destination_keys
    }
    if set(destinations) != destination_keys:
        raise StalePlan("destination account missing")
    account_ids = {reservation.account_id for _, reservation, _, _, _ in amounts} | set(
        destinations.values()
    )
    accounts = {
        account.id: account
        for account in session.scalars(
            select(Account)
            .where(Account.id.in_(account_ids))
            .order_by(Account.id)
            .with_for_update()
        ).all()
    }
    if len(accounts) != len(account_ids):
        raise StalePlan("account disappeared")
    changes = defaultdict(lambda: [Decimal(0), Decimal(0)])
    with localcontext() as context:
        context.prec = 80
        for order, reservation, snapshot, source_amount, destination_amount in amounts:
            source = accounts[reservation.account_id]
            destination = accounts[
                destinations[(order.user_id, order.destination_currency)]
            ]
            if (
                source.user_id != order.user_id
                or source.currency_code != order.source_currency
            ):
                raise StalePlan("reservation ownership mismatch")
            changes[source.id][1] -= source_amount
            changes[destination.id][0] += destination_amount
        per_currency = defaultdict(Decimal)
        for account_id, (available_delta, reserved_delta) in changes.items():
            account = accounts[account_id]
            available = account.available + available_delta
            reserved = account.reserved + reserved_delta
            if available < 0 or reserved < 0 or available + reserved > MAX_BALANCE:
                raise StalePlan("balance changed or destination is full")
            per_currency[account.currency_code] += available_delta + reserved_delta
        if any(delta != 0 for delta in per_currency.values()):
            raise ValueError("cycle ledger is not balanced by currency")
        tx = LedgerTransaction(kind="CYCLE_SETTLEMENT")
        session.add(tx)
        session.flush()
        cycle = CycleExecution(
            batch_id=batch_id,
            selection_id=selection_id,
            path=[list(pair) for pair in path],
            flow_numerator=str(flow.numerator),
            flow_denominator=str(flow.denominator),
            edge_count=len(path),
            status="SETTLED",
            transaction_id=tx.id,
        )
        session.add(cycle)
        session.flush()
        for account_id, (available_delta, reserved_delta) in changes.items():
            account = accounts[account_id]
            account.available += available_delta
            account.reserved += reserved_delta
            session.add(
                LedgerEntry(
                    transaction_id=tx.id,
                    account_id=account_id,
                    available_delta=available_delta,
                    reserved_delta=reserved_delta,
                )
            )
        events = []
        for order, reservation, snapshot, source_amount, destination_amount in amounts:
            order.remaining -= source_amount
            reservation.remaining -= source_amount
            snapshot.remaining -= source_amount
            order.status = "FILLED" if order.remaining == 0 else "PARTIALLY_FILLED"
            session.add(
                OrderFill(
                    order_id=order.id,
                    cycle_id=cycle.id,
                    source_amount=source_amount,
                    destination_amount=destination_amount,
                )
            )
            event = ActivityEvent(
                user_id=order.user_id,
                order_id=order.id,
                transaction_id=tx.id,
                kind="ORDER_FILLED"
                if order.status == "FILLED"
                else "ORDER_PARTIALLY_FILLED",
            )
            session.add(event)
            events.append(event)
        session.flush()
        return [event.id for event in events]


def _ratio(value):
    return {"numerator": str(value.numerator), "denominator": str(value.denominator)}


def record_selection(
    engine, batch_id, orders, values, selected, cycles, fallback, status
):
    raw = capacities(orders, values)
    eligible = capacities(orders, values, representable=True)
    pairs = [
        {
            "source": a,
            "destination": b,
            "raw_capacity": _ratio(raw[a, b]),
            "representable_capacity": _ratio(eligible[a, b]),
        }
        for a, b in sorted(raw)
    ]
    decomposition = [
        {"path": [list(pair) for pair in path], "allocated_flow": _ratio(flow)}
        for path, flow in selected[2]
    ]
    planned = [
        {
            "path": [list(pair) for pair in path],
            "cycle_flow": _ratio(flow),
            "order_count": len(legs),
        }
        for path, flow, legs in cycles
    ]
    with Session(engine) as session, session.begin():
        trace = BatchSelection(
            batch_id=batch_id,
            source=selected[0],
            source_flow_numerator=str(selected[1].numerator),
            source_flow_denominator=str(selected[1].denominator),
            graph={"pairs": pairs, "fallback": fallback},
            decomposition=decomposition,
            planned_cycles=planned,
            status=status,
        )
        session.add(trace)
        session.flush()
        return trace.id


def run_batch(engine, max_failures=3):
    """Take the session advisory lock; return None if another batch owns it."""
    if engine.dialect.name != "postgresql":
        raise ValueError("batch processing requires PostgreSQL")
    with engine.connect() as lock_connection:
        acquired = lock_connection.scalar(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_KEY}
        )
        lock_connection.commit()
        if not acquired:
            return None
        batch_id = None
        try:
            # A crashed worker releases its advisory lock; unfinished runs are recoverable.
            with Session(engine) as session, session.begin():
                for previous in session.scalars(
                    select(Batch).where(Batch.status == "RUNNING").with_for_update()
                ):
                    previous.status = "INTERRUPTED"
                    previous.finished_at = datetime.now(timezone.utc)
            batch_id = capture(engine)
            if batch_id is None:
                return None
            failures = 0
            while True:
                orders, values = plan_input(engine, batch_id)
                selected, cycles = settle_selected(orders, values)
                if selected is None:
                    break
                if not selected[1]:
                    record_selection(
                        engine, batch_id, orders, values, selected, [], False, "NO_FLOW"
                    )
                    break
                fallback_used = False
                if not cycles:
                    fallback = fallback_cycle(orders, values)
                    if fallback is None:
                        record_selection(
                            engine,
                            batch_id,
                            orders,
                            values,
                            selected,
                            [],
                            False,
                            "NO_EXACT_CYCLE",
                        )
                        break
                    cycles = [fallback]
                    fallback_used = True
                selection_id = record_selection(
                    engine,
                    batch_id,
                    orders,
                    values,
                    selected,
                    cycles,
                    fallback_used,
                    "PLANNED",
                )
                replan = False
                for path, flow, legs in cycles:
                    try:
                        with Session(engine) as session, session.begin():
                            event_ids = settle_cycle(
                                session,
                                batch_id,
                                path,
                                flow,
                                legs,
                                values,
                                selection_id,
                            )
                        failures = 0
                        try:
                            with engine.begin() as connection:
                                for event_id in event_ids:
                                    connection.execute(
                                        text(
                                            "SELECT pg_notify('rewardtrade_events', :id)"
                                        ),
                                        {"id": str(event_id)},
                                    )
                        except Exception:
                            LOG.warning(
                                "Cycle committed; notification failed", exc_info=True
                            )
                    except Exception:
                        failures += 1
                        LOG.exception(
                            "Cycle settlement failed; replanning batch %s", batch_id
                        )
                        replan = True
                        break
                with Session(engine) as session, session.begin():
                    trace = session.get(BatchSelection, selection_id)
                    trace.status = "RETRY" if replan else "EXHAUSTED"
                if replan and failures >= max_failures:
                    break
            with Session(engine) as session, session.begin():
                batch = session.get(Batch, batch_id)
                batch.status = (
                    "PARTIAL_FAILURE" if failures >= max_failures else "COMPLETED"
                )
                batch.finished_at = datetime.now(timezone.utc)
            return batch_id
        except Exception:
            if batch_id is not None:
                with Session(engine) as session, session.begin():
                    batch = session.get(Batch, batch_id)
                    batch.status = "FAILED"
                    batch.finished_at = datetime.now(timezone.utc)
            raise
        finally:
            lock_connection.execute(
                text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY}
            )
            lock_connection.commit()
