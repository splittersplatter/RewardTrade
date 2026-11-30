"""Transactional, balanced point movements; callers own the transaction."""

from decimal import Decimal, localcontext

from sqlalchemy import select

from app.models import Account, LedgerEntry, LedgerTransaction


class InsufficientFunds(Exception):
    pass


class BalanceLimit(Exception):
    pass


def transfer(session, source_id, destination_id, amount, kind):
    if (
        source_id == destination_id
        or not isinstance(amount, Decimal)
        or not amount.is_finite()
        or amount <= 0
        or amount.as_tuple().exponent < -8
    ):
        raise ValueError("invalid transfer")
    accounts = session.scalars(
        select(Account)
        .where(Account.id.in_([source_id, destination_id]))
        .order_by(Account.id)
        .with_for_update()
    ).all()
    by_id = {account.id: account for account in accounts}
    if (
        len(by_id) != 2
        or by_id[source_id].currency_code != by_id[destination_id].currency_code
    ):
        raise ValueError("accounts must exist and use the same currency")
    source, destination = by_id[source_id], by_id[destination_id]
    if source.owner_type == "USER" and source.available < amount:
        raise InsufficientFunds()
    with localcontext() as context:
        context.prec = 80
        if (
            destination.owner_type == "USER"
            and destination.available + destination.reserved + amount
            > Decimal("99999999999999999999.99999999")
        ):
            raise BalanceLimit()
        source.available -= amount
        destination.available += amount
    transaction = LedgerTransaction(kind=kind)
    session.add(transaction)
    session.flush()
    session.add_all(
        [
            LedgerEntry(
                transaction_id=transaction.id,
                account_id=source.id,
                available_delta=-amount,
                reserved_delta=Decimal(0),
            ),
            LedgerEntry(
                transaction_id=transaction.id,
                account_id=destination.id,
                available_delta=amount,
                reserved_delta=Decimal(0),
            ),
        ]
    )
    return transaction, destination
