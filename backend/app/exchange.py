"""Exact simulated instant exchange calculations and atomic settlement."""

import re
from decimal import Decimal, localcontext
from fractions import Fraction

from sqlalchemy import select

from app.models import (
    Account,
    ActivityEvent,
    InstantExchange,
    LedgerEntry,
    LedgerTransaction,
    ReferenceValue,
    ReferenceVersion,
    User,
)

TICKS = 100_000_000
MAX_TICKS = 10**28 - 1


class ExchangeError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def parse_request(data):
    if not isinstance(data, dict):
        raise ExchangeError("JSON object required")
    source, destination, amount = (
        data.get("source_currency"),
        data.get("destination_currency"),
        data.get("source_amount"),
    )
    if (
        not isinstance(source, str)
        or not isinstance(destination, str)
        or not source
        or not destination
        or source == destination
    ):
        raise ExchangeError("Two different currencies are required")
    if (
        not isinstance(amount, str)
        or not re.fullmatch(r"[0-9]{1,20}(?:\.[0-9]{1,8})?", amount)
        or Decimal(amount) <= 0
    ):
        raise ExchangeError(
            "Amount must be a positive decimal with at most eight fractional digits"
        )
    return source, destination, Decimal(amount)


def latest_version(session):
    version = session.scalar(
        select(ReferenceVersion)
        .where(ReferenceVersion.sealed.is_(True))
        .order_by(ReferenceVersion.id.desc())
        .limit(1)
    )
    if version is None:
        raise ExchangeError("No reference value snapshot is available", 503)
    return version


def quote(session, source, destination, amount, version=None):
    version = version or latest_version(session)
    values = {
        v.currency_code: v.value
        for v in session.scalars(
            select(ReferenceValue).where(
                ReferenceValue.version_id == version.id,
                ReferenceValue.currency_code.in_([source, destination]),
            )
        )
    }
    if len(values) != 2:
        raise ExchangeError("Unknown currency")
    rate = Fraction(values[source]) / Fraction(values[destination])
    exact = Fraction(amount) * rate * TICKS
    ticks = exact.numerator // exact.denominator
    if ticks <= 0 or ticks > MAX_TICKS:
        raise ExchangeError(
            "Destination amount is outside the supported precision or range"
        )
    with localcontext() as context:
        context.prec = 80
        destination_amount = Decimal(ticks) / TICKS
    return {
        "source_currency": source,
        "destination_currency": destination,
        "source_amount": format(amount, "f"),
        "destination_amount": format(destination_amount, "f"),
        "rate_numerator": str(rate.numerator),
        "rate_denominator": str(rate.denominator),
        "reference_version": version.id,
        "precision": "Destination amount is rounded down to eight decimal places.",
        "simulated": True,
    }


def execute(session, user_id, key, source, destination, amount, expected_version):
    # Serializing per user protects idempotency, including simultaneous retries.
    session.scalar(select(User).where(User.id == user_id).with_for_update())
    existing = session.scalar(
        select(InstantExchange).where(
            InstantExchange.user_id == user_id, InstantExchange.idempotency_key == key
        )
    )
    if existing:
        if (
            existing.source_currency,
            existing.destination_currency,
            existing.source_amount,
            existing.reference_version_id,
        ) != (source, destination, amount, expected_version):
            raise ExchangeError(
                "Idempotency key was already used for a different request", 409
            )
        result = quote(
            session,
            source,
            destination,
            amount,
            session.get(ReferenceVersion, existing.reference_version_id),
        )
        result.update(
            id=existing.id,
            transaction_id=existing.transaction_id,
            destination_amount=format(existing.destination_amount, "f"),
        )
        result["_event_id"] = session.scalar(
            select(ActivityEvent.id).where(
                ActivityEvent.transaction_id == existing.transaction_id,
                ActivityEvent.kind == "INSTANT_EXCHANGE",
            )
        )
        return result, True
    version = latest_version(session)
    if version.id != expected_version:
        raise ExchangeError("The reference values changed; request a new quote", 409)
    result = quote(session, source, destination, amount, version)
    output = Decimal(result["destination_amount"])
    keys = [f"user:{user_id}", "platform:exchange"]
    accounts = session.scalars(
        select(Account)
        .where(
            Account.owner_key.in_(keys),
            Account.currency_code.in_([source, destination]),
        )
        .order_by(Account.id)
        .with_for_update()
    ).all()
    lookup = {(a.owner_key, a.currency_code): a for a in accounts}
    try:
        user_source = lookup[(keys[0], source)]
        user_destination = lookup[(keys[0], destination)]
        platform_source = lookup[(keys[1], source)]
        platform_destination = lookup[(keys[1], destination)]
    except KeyError:
        raise ExchangeError("An account for this currency is unavailable") from None
    if user_source.available < amount:
        raise ExchangeError("Insufficient available balance", 409)
    with localcontext() as context:
        context.prec = 80
        if user_destination.available + user_destination.reserved + output > Decimal(
            "99999999999999999999.99999999"
        ):
            raise ExchangeError("Destination balance exceeds the supported range", 409)
        for account, delta in [
            (user_source, -amount),
            (platform_source, amount),
            (platform_destination, -output),
            (user_destination, output),
        ]:
            account.available += delta
    tx = LedgerTransaction(kind="INSTANT_EXCHANGE")
    session.add(tx)
    session.flush()
    for account, delta in [
        (user_source, -amount),
        (platform_source, amount),
        (platform_destination, -output),
        (user_destination, output),
    ]:
        session.add(
            LedgerEntry(
                transaction_id=tx.id,
                account_id=account.id,
                available_delta=delta,
                reserved_delta=Decimal(0),
            )
        )
    record = InstantExchange(
        user_id=user_id,
        source_currency=source,
        destination_currency=destination,
        source_amount=amount,
        destination_amount=output,
        reference_version_id=version.id,
        transaction_id=tx.id,
        idempotency_key=key,
    )
    session.add(record)
    event = ActivityEvent(
        user_id=user_id, transaction_id=tx.id, kind="INSTANT_EXCHANGE"
    )
    session.add(event)
    session.flush()
    result.update(id=record.id, transaction_id=tx.id, _event_id=event.id)
    return result, False
