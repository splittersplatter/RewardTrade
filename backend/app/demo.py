"""Shared demo issuance service used by the faucet and funded load generator."""

from sqlalchemy import select

from app.exchange import ExchangeError
from app.ledger import BalanceLimit, transfer
from app.models import Account, ActivityEvent


def issue(session, user_id, currency, amount):
    accounts = session.scalars(
        select(Account)
        .where(
            Account.currency_code == currency,
            Account.owner_key.in_([f"user:{user_id}", "platform:faucet"]),
        )
        .order_by(Account.id)
        .with_for_update()
    ).all()
    user_account = next((a for a in accounts if a.user_id == user_id), None)
    platform = next((a for a in accounts if a.owner_key == "platform:faucet"), None)
    if user_account is None or platform is None:
        raise ExchangeError("Unknown or unavailable currency")
    try:
        tx, user_account = transfer(
            session, platform.id, user_account.id, amount, "DEMO_FAUCET"
        )
    except BalanceLimit:
        raise ExchangeError(
            "Destination balance exceeds the supported range", 409
        ) from None
    session.add(
        ActivityEvent(user_id=user_id, transaction_id=tx.id, kind="DEMO_FAUCET")
    )
    return {
        "transaction_id": tx.id,
        "currency": currency,
        "amount": str(amount),
        "available": format(user_account.available, "f"),
    }
