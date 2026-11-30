"""Order reservations and lifecycle, using database row locks."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
from fractions import Fraction

from sqlalchemy import func, select

from app.exchange import ExchangeError, latest_version
from app.models import (
    Account,
    ActivityEvent,
    LedgerEntry,
    LedgerTransaction,
    Order,
    OrderFill,
    ReferenceValue,
    Reservation,
    User,
)

OPEN = ("OPEN", "PARTIALLY_FILLED")


def snapshot_estimate(session, source, destination, amount):
    version = latest_version(session)
    values = {
        item.currency_code: item.value
        for item in session.scalars(
            select(ReferenceValue).where(
                ReferenceValue.version_id == version.id,
                ReferenceValue.currency_code.in_([source, destination]),
            )
        )
    }
    if len(values) != 2:
        raise ExchangeError("Unknown currency")
    result = Fraction(amount) * Fraction(values[source]) / Fraction(values[destination])
    ticks = (result * 100_000_000).numerator // (result * 100_000_000).denominator
    # Estimates may be zero or exceed the database point range; neither invalidates an order.
    with localcontext() as context:
        context.prec = 100
        estimate = format(Decimal(ticks) / Decimal(100_000_000), "f")
    return {
        "estimated_destination_amount": estimate,
        "estimate_reference_version": version.id,
    }


def represent(session, order):
    fills = session.scalars(
        select(OrderFill).where(OrderFill.order_id == order.id).order_by(OrderFill.id)
    ).all()
    return {
        "id": order.id,
        "source_currency": order.source_currency,
        "destination_currency": order.destination_currency,
        "source_amount": format(order.offered, "f"),
        "remaining": format(order.remaining, "f"),
        "status": order.status,
        "created_at": order.created_at.isoformat(),
        "expires_at": order.expires_at.isoformat(),
        "fills": [
            {
                "id": fill.id,
                "cycle_id": fill.cycle_id,
                "source_amount": format(fill.source_amount, "f"),
                "destination_amount": format(fill.destination_amount, "f"),
            }
            for fill in fills
        ],
    }


def place(session, user_id, source, destination, amount, key, ttl):
    session.scalar(select(User).where(User.id == user_id).with_for_update())
    existing = session.scalar(
        select(Order).where(Order.user_id == user_id, Order.idempotency_key == key)
    )
    if existing:
        if (
            existing.source_currency,
            existing.destination_currency,
            existing.offered,
        ) != (source, destination, amount):
            raise ExchangeError(
                "Idempotency key was already used for a different request", 409
            )
        return existing, True
    # Validate both currencies in the current snapshot, but do not lock the order to it.
    snapshot_estimate(session, source, destination, amount)
    account = session.scalar(
        select(Account)
        .where(Account.user_id == user_id, Account.currency_code == source)
        .with_for_update()
    )
    if (
        account is None
        or session.scalar(
            select(Account.id).where(
                Account.user_id == user_id, Account.currency_code == destination
            )
        )
        is None
    ):
        raise ExchangeError("An account for this currency is unavailable")
    if account.available < amount:
        raise ExchangeError("Insufficient available balance", 409)
    with localcontext() as context:
        context.prec = 80
        account.available -= amount
        account.reserved += amount
    tx = LedgerTransaction(kind="ORDER_RESERVATION")
    session.add(tx)
    order = Order(
        user_id=user_id,
        source_currency=source,
        destination_currency=destination,
        offered=amount,
        remaining=amount,
        status="OPEN",
        idempotency_key=key,
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=ttl),
    )
    session.add(order)
    session.flush()
    session.add_all(
        [
            Reservation(order_id=order.id, account_id=account.id, remaining=amount),
            LedgerEntry(
                transaction_id=tx.id,
                account_id=account.id,
                available_delta=-amount,
                reserved_delta=amount,
            ),
            ActivityEvent(
                user_id=user_id,
                order_id=order.id,
                transaction_id=tx.id,
                kind="ORDER_PLACED",
            ),
        ]
    )
    session.flush()
    return order, False


def release_locked(session, order, status):
    """Caller holds the order lock. A settlement must lock orders before reservations/accounts."""
    if order.status not in OPEN:
        return False
    reservation = session.scalar(
        select(Reservation).where(Reservation.order_id == order.id).with_for_update()
    )
    if reservation is None or reservation.remaining != order.remaining:
        raise RuntimeError("order and reservation are inconsistent")
    account = session.scalar(
        select(Account).where(Account.id == reservation.account_id).with_for_update()
    )
    if (
        account is None
        or account.user_id != order.user_id
        or account.currency_code != order.source_currency
        or account.reserved < reservation.remaining
    ):
        raise RuntimeError("reservation and account are inconsistent")
    amount = reservation.remaining
    with localcontext() as context:
        context.prec = 80
        account.reserved -= amount
        account.available += amount
    reservation.remaining = Decimal(0)
    order.status = status
    tx = LedgerTransaction(kind="ORDER_RELEASE")
    session.add(tx)
    session.flush()
    session.add_all(
        [
            LedgerEntry(
                transaction_id=tx.id,
                account_id=account.id,
                available_delta=amount,
                reserved_delta=-amount,
            ),
            ActivityEvent(
                user_id=order.user_id,
                order_id=order.id,
                transaction_id=tx.id,
                kind=f"ORDER_{status}",
            ),
        ]
    )
    session.flush()
    return True


def expire_due(session):
    order = session.scalar(
        select(Order)
        .where(Order.status.in_(OPEN), Order.expires_at <= func.now())
        .order_by(Order.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if order is None:
        return False
    release_locked(session, order, "EXPIRED")
    return True
