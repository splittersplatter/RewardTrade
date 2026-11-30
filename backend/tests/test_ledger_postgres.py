"""PostgreSQL integration tests; TEST_DATABASE_ADMIN_URL must allow CREATE DATABASE."""

import os
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app import create_app
from app.models import Account, LedgerEntry
from app.routes import reconcile


@pytest.fixture(scope="module")
def database():
    admin_url = os.environ.get("TEST_DATABASE_ADMIN_URL")
    if not admin_url:
        pytest.skip("set TEST_DATABASE_ADMIN_URL for PostgreSQL integration tests")
    name = "rewardtrade_test_" + uuid.uuid4().hex
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    url = make_url(admin_url).set(database=name).render_as_string(hide_password=False)
    env = {**os.environ, "DATABASE_URL": url}
    backend = Path(__file__).resolve().parents[1]
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=backend,
            env=env,
            check=True,
        )
        subprocess.run(
            [sys.executable, "-m", "app.seed"], cwd=backend, env=env, check=True
        )
        yield url
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture
def app(database):
    return create_app(
        {
            "TESTING": True,
            "DATABASE_URL": database,
            "DEMO_MODE": True,
            "TOKEN_SECRET": "test-only-secret",
        }
    )


def register(client, email):
    response = client.post(
        "/auth/register", json={"email": email, "password": "correct horse battery"}
    )
    assert response.status_code == 201
    return {"Authorization": "Bearer " + response.json["token"]}


def test_faucet_ownership_and_ledger_immutability(app):
    client = app.test_client()
    headers = register(client, "one@example.test")
    other = register(client, "two@example.test")
    accounts = client.get("/accounts", headers=headers).json
    assert len(accounts) == 3
    assert all(
        a["available"] == "0E-8" or a["available"] == "0.00000000" for a in accounts
    )
    account_id = next(a["id"] for a in accounts if a["currency"] == "AIR")
    assert (
        client.get(f"/accounts/{account_id}/ledger", headers=other).status_code == 404
    )
    assert (
        client.post(
            "/demo/faucet", headers=headers, json={"currency": "AIR", "amount": []}
        ).status_code
        == 400
    )
    response = client.post(
        "/demo/faucet", headers=headers, json={"currency": "AIR", "amount": "100"}
    )
    assert response.status_code == 201
    assert (
        client.get("/activity", headers=headers).json[0]["transaction_id"]
        == response.json["transaction_id"]
    )
    assert client.get("/activity", headers=other).json == []
    ledger = client.get(f"/accounts/{account_id}/ledger", headers=headers).json
    assert (
        len(ledger) == 1
        and ledger[0]["transaction_id"] == response.json["transaction_id"]
    )
    with Session(app.extensions["db_engine"]) as session:
        assert reconcile(session, account_id)
        platform = session.scalar(
            select(Account).where(
                Account.owner_key == "platform:faucet", Account.currency_code == "AIR"
            )
        )
        assert reconcile(session, platform.id)
        entry = session.scalar(
            select(LedgerEntry).where(LedgerEntry.account_id == account_id)
        )
        entry_id = entry.id
    with app.extensions["db_engine"].connect() as conn:
        with pytest.raises(DBAPIError):
            conn.execute(
                text("UPDATE ledger_entries SET available_delta=0 WHERE id=:id"),
                {"id": entry_id},
            )
        conn.rollback()
    assert (
        client.post(
            "/auth/login",
            json={"email": "one@example.test", "password": "incorrect password"},
        ).status_code
        == 401
    )
    assert client.get("/accounts").status_code == 401
    disabled = create_app(
        {
            "TESTING": True,
            "DATABASE_URL": app.config["DATABASE_URL"],
            "DEMO_MODE": False,
            "TOKEN_SECRET": "test-only-secret",
        }
    )
    assert (
        disabled.test_client()
        .post(
            "/demo/faucet", headers=headers, json={"currency": "AIR", "amount": "100"}
        )
        .status_code
        == 404
    )
    assert disabled.test_client().get("/config").json["faucet_presets"] == []


def test_tokens_expire_and_presets_are_configurable(app):
    from unittest.mock import patch
    from app.routes import serializer

    client = app.test_client()
    headers = register(client, "expiry@example.test")
    user_id = client.get("/auth/me", headers=headers).json["id"]
    with app.app_context(), patch("itsdangerous.timed.time.time", return_value=1):
        expired = serializer().dumps(user_id)
    assert (
        client.get(
            "/accounts", headers={"Authorization": "Bearer " + expired}
        ).status_code
        == 401
    )
    custom = create_app(
        {
            "TESTING": True,
            "DATABASE_URL": app.config["DATABASE_URL"],
            "DEMO_MODE": True,
            "TOKEN_SECRET": "test-only-secret",
            "FAUCET_PRESETS": "12.5,42",
        }
    )
    custom_client = custom.test_client()
    assert custom_client.get("/config").json["faucet_presets"] == ["12.5", "42"]
    assert (
        custom_client.post(
            "/demo/faucet", headers=headers, json={"currency": "AIR", "amount": "100"}
        ).status_code
        == 400
    )
    assert (
        custom_client.post(
            "/demo/faucet", headers=headers, json={"currency": "AIR", "amount": "12.5"}
        ).status_code
        == 201
    )


def test_parallel_credits_are_atomic(app):
    client = app.test_client()
    headers = register(client, "parallel@example.test")
    account = next(
        a
        for a in client.get("/accounts", headers=headers).json
        if a["currency"] == "SHOP"
    )

    def credit(_):
        return (
            app.test_client()
            .post(
                "/demo/faucet",
                headers=headers,
                json={"currency": "SHOP", "amount": "100"},
            )
            .status_code
        )

    with ThreadPoolExecutor(max_workers=8) as executor:
        assert list(executor.map(credit, range(8))) == [201] * 8
    with Session(app.extensions["db_engine"]) as session:
        assert session.get(Account, account["id"]).available == 800
        assert reconcile(session, account["id"])
        platform = session.scalar(
            select(Account).where(
                Account.owner_key == "platform:faucet", Account.currency_code == "SHOP"
            )
        )
        assert reconcile(session, platform.id)


def test_competing_debits_cannot_overspend(app):
    from decimal import Decimal
    from app.ledger import InsufficientFunds, transfer

    client = app.test_client()
    owner = register(client, "spend@example.test")
    recipient = register(client, "recipient@example.test")
    assert (
        client.post(
            "/demo/faucet", headers=owner, json={"currency": "STAY", "amount": "100"}
        ).status_code
        == 201
    )
    source = next(
        a
        for a in client.get("/accounts", headers=owner).json
        if a["currency"] == "STAY"
    )
    target = next(
        a
        for a in client.get("/accounts", headers=recipient).json
        if a["currency"] == "STAY"
    )

    def debit(_):
        try:
            with Session(app.extensions["db_engine"]) as session, session.begin():
                transfer(
                    session, source["id"], target["id"], Decimal("100"), "TEST_TRANSFER"
                )
            return "ok"
        except InsufficientFunds:
            return "insufficient"

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(debit, range(2))) == ["insufficient", "ok"]
    with Session(app.extensions["db_engine"]) as session:
        assert session.get(Account, source["id"]).available == 0
        assert session.get(Account, target["id"]).available == 100
        assert reconcile(session, source["id"]) and reconcile(session, target["id"])


def test_reference_snapshots_are_complete_and_immutable(app):
    engine = app.extensions["db_engine"]
    with engine.connect() as conn:
        version = conn.execute(
            text(
                "SELECT id FROM reference_versions WHERE sealed ORDER BY id DESC LIMIT 1"
            )
        ).scalar_one()
        assert (
            conn.execute(
                text("SELECT count(*) FROM reference_values WHERE version_id=:v"),
                {"v": version},
            ).scalar_one()
            == 3
        )
        for sql in [
            "UPDATE reference_values SET value=99 WHERE version_id=:v",
            "DELETE FROM reference_values WHERE version_id=:v",
            "UPDATE reference_versions SET sealed=false WHERE id=:v",
            "INSERT INTO reference_values (version_id, currency_code, value) VALUES (:v, 'AIR', 9)",
        ]:
            with pytest.raises(DBAPIError):
                conn.execute(text(sql), {"v": version})
            conn.rollback()
        new_version = conn.execute(
            text("INSERT INTO reference_versions (sealed) VALUES (false) RETURNING id")
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO reference_values (version_id,currency_code,value) VALUES (:v,'AIR',2)"
            ),
            {"v": new_version},
        )
        with pytest.raises(DBAPIError):
            conn.execute(
                text("UPDATE reference_versions SET sealed=true WHERE id=:v"),
                {"v": new_version},
            )
        conn.rollback()


def test_user_account_ownership_constraint(app):
    engine = app.extensions["db_engine"]
    with engine.connect() as conn:
        with pytest.raises(DBAPIError):
            conn.execute(
                text(
                    "INSERT INTO accounts (owner_type, owner_key, user_id, currency_code, available, reserved) VALUES ('FAKE', 'fake', NULL, 'AIR', -1, 0)"
                )
            )
        conn.rollback()


def test_exchange_quote_precision_and_idempotency(app):
    from app.models import InstantExchange

    client = app.test_client()
    headers = register(client, "exchange@example.test")
    assert (
        client.post(
            "/demo/faucet", headers=headers, json={"currency": "AIR", "amount": "100"}
        ).status_code
        == 201
    )
    payload = {
        "source_currency": "AIR",
        "destination_currency": "SHOP",
        "source_amount": "10",
    }
    quoted = client.post("/exchanges/quote", headers=headers, json=payload)
    assert quoted.status_code == 200
    assert quoted.json["destination_amount"] == "20"
    assert (quoted.json["rate_numerator"], quoted.json["rate_denominator"]) == (
        "2",
        "1",
    )
    headers = {**headers, "Idempotency-Key": "same-request"}
    payload["reference_version"] = quoted.json["reference_version"]
    first = client.post("/exchanges", headers=headers, json=payload)
    assert first.status_code == 201
    again = client.post("/exchanges", headers=headers, json=payload)
    assert again.status_code == 200 and again.json["id"] == first.json["id"]
    assert (
        client.post(
            "/exchanges", headers=headers, json={**payload, "source_amount": "11"}
        ).status_code
        == 409
    )
    balances = {a["currency"]: a for a in client.get("/accounts", headers=headers).json}
    assert balances["AIR"]["available"] == "90.00000000"
    assert balances["SHOP"]["available"] == "20.00000000"
    with Session(app.extensions["db_engine"]) as session:
        record = session.get(InstantExchange, first.json["id"])
        entries = session.scalars(
            select(LedgerEntry).where(
                LedgerEntry.transaction_id == record.transaction_id
            )
        ).all()
        assert len(entries) == 4
        assert all(reconcile(session, e.account_id) for e in entries)
    activity = client.get("/activity", headers=headers).json
    assert sum(event["kind"] == "INSTANT_EXCHANGE" for event in activity) == 1
    fractional = client.post(
        "/exchanges/quote",
        headers=headers,
        json={
            "source_currency": "SHOP",
            "destination_currency": "STAY",
            "source_amount": "1",
        },
    )
    assert fractional.json["destination_amount"] == "0.33333333"
    assert (
        client.post(
            "/exchanges/quote",
            headers=headers,
            json={
                "source_currency": "SHOP",
                "destination_currency": "STAY",
                "source_amount": "0.00000001",
            },
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/exchanges/quote",
            headers=headers,
            json={
                "source_currency": "SHOP",
                "destination_currency": "STAY",
                "source_amount": 1.0,
            },
        ).status_code
        == 400
    )


def test_concurrent_exchange_retries_settle_once(app):
    client = app.test_client()
    headers = register(client, "retry-exchange@example.test")
    client.post(
        "/demo/faucet", headers=headers, json={"currency": "AIR", "amount": "100"}
    )
    payload = {
        "source_currency": "AIR",
        "destination_currency": "SHOP",
        "source_amount": "75",
    }
    payload["reference_version"] = client.post(
        "/exchanges/quote", headers=headers, json=payload
    ).json["reference_version"]
    headers = {**headers, "Idempotency-Key": "concurrent-key"}

    def send(_):
        result = app.test_client().post("/exchanges", headers=headers, json=payload)
        return result.status_code, result.json["id"]

    with ThreadPoolExecutor(max_workers=6) as executor:
        outcomes = list(executor.map(send, range(6)))
    assert sorted(status for status, _ in outcomes) == [200, 200, 200, 200, 200, 201]
    assert len({record for _, record in outcomes}) == 1
    balances = {a["currency"]: a for a in client.get("/accounts", headers=headers).json}
    assert balances["AIR"]["available"] == "25.00000000"
    assert balances["SHOP"]["available"] == "150.00000000"


def test_exchange_failure_leaves_no_partial_ledger(app):
    client = app.test_client()
    headers = register(client, "unfunded-exchange@example.test")
    payload = {
        "source_currency": "AIR",
        "destination_currency": "SHOP",
        "source_amount": "5",
    }
    payload["reference_version"] = client.post(
        "/exchanges/quote", headers=headers, json=payload
    ).json["reference_version"]
    assert (
        client.post(
            "/exchanges",
            headers={**headers, "Idempotency-Key": "unfunded"},
            json=payload,
        ).status_code
        == 409
    )
    accounts = client.get("/accounts", headers=headers).json
    assert all(a["available"] == "0.00000000" for a in accounts)
    assert client.get("/activity", headers=headers).json == []


def test_exchange_publish_after_commit_and_rate_change(app):
    import psycopg
    from app.models import ReferenceValue, ReferenceVersion

    client = app.test_client()
    headers = register(client, "rates-exchange@example.test")
    client.post(
        "/demo/faucet", headers=headers, json={"currency": "AIR", "amount": "100"}
    )
    payload = {
        "source_currency": "AIR",
        "destination_currency": "SHOP",
        "source_amount": "10",
    }
    quoted = client.post("/exchanges/quote", headers=headers, json=payload).json
    payload["reference_version"] = quoted["reference_version"]
    headers = {**headers, "Idempotency-Key": "rate-retry"}
    listener_url = (
        make_url(app.config["DATABASE_URL"])
        .set(drivername="postgresql")
        .render_as_string(hide_password=False)
    )
    with psycopg.connect(listener_url, autocommit=True) as listener:
        listener.execute("LISTEN rewardtrade_events")
        completed = client.post("/exchanges", headers=headers, json=payload)
        assert completed.status_code == 201
        note = next(listener.notifies(timeout=3, stop_after=1), None)
        assert note is not None
        with Session(app.extensions["db_engine"]) as session:
            from app.models import ActivityEvent

            event = session.get(ActivityEvent, int(note.payload))
            assert (
                event is not None
                and event.transaction_id == completed.json["transaction_id"]
            )
    with Session(app.extensions["db_engine"]) as session, session.begin():
        version = ReferenceVersion(sealed=False)
        session.add(version)
        session.flush()
        for code, value in [("AIR", "3"), ("SHOP", "1"), ("STAY", "3")]:
            session.add(
                ReferenceValue(version_id=version.id, currency_code=code, value=value)
            )
        session.flush()
        version.sealed = True
    assert (
        client.post(
            "/exchanges",
            headers={**headers, "Idempotency-Key": "stale-quote"},
            json=payload,
        ).status_code
        == 409
    )
    replay = client.post("/exchanges", headers=headers, json=payload)
    assert replay.status_code == 200 and replay.json["id"] == completed.json["id"]
    refreshed = client.post(
        "/exchanges/quote",
        headers=headers,
        json={
            key: payload[key]
            for key in ("source_currency", "destination_currency", "source_amount")
        },
    )
    assert refreshed.json["destination_amount"] == "30"


def test_exchange_transaction_rolls_back_after_writes(app):
    from decimal import Decimal
    from app.exchange import execute
    from app.models import InstantExchange

    client = app.test_client()
    headers = register(client, "rollback-exchange@example.test")
    client.post(
        "/demo/faucet", headers=headers, json={"currency": "AIR", "amount": "100"}
    )
    user_id = client.get("/auth/me", headers=headers).json["id"]
    payload = {
        "source_currency": "AIR",
        "destination_currency": "SHOP",
        "source_amount": "10",
    }
    version = client.post("/exchanges/quote", headers=headers, json=payload).json[
        "reference_version"
    ]
    with (
        pytest.raises(RuntimeError),
        Session(app.extensions["db_engine"]) as session,
        session.begin(),
    ):
        execute(session, user_id, "rollback-test", "AIR", "SHOP", Decimal(10), version)
        raise RuntimeError("simulated failure before commit")
    with Session(app.extensions["db_engine"]) as session:
        assert (
            session.scalar(
                select(InstantExchange).where(
                    InstantExchange.idempotency_key == "rollback-test"
                )
            )
            is None
        )
    accounts = {a["currency"]: a for a in client.get("/accounts", headers=headers).json}
    assert accounts["AIR"]["available"] == "100.00000000"
    assert accounts["SHOP"]["available"] == "0.00000000"
    assert all(
        event["kind"] != "INSTANT_EXCHANGE"
        for event in client.get("/activity", headers=headers).json
    )


def test_order_placement_cancellation_and_ownership(app):
    client = app.test_client()
    owner = register(client, "order-owner@example.test")
    other = register(client, "order-other@example.test")
    client.post(
        "/demo/faucet", headers=owner, json={"currency": "AIR", "amount": "100"}
    )
    payload = {
        "source_currency": "AIR",
        "destination_currency": "SHOP",
        "source_amount": "40",
    }
    estimate = client.post("/orders/estimate", headers=owner, json=payload)
    assert (
        estimate.json["estimated_destination_amount"]
        == client.post("/exchanges/quote", headers=owner, json=payload).json[
            "destination_amount"
        ]
    )
    headers = {**owner, "Idempotency-Key": "order-1"}
    placed = client.post("/orders", headers=headers, json=payload)
    assert placed.status_code == 201 and placed.json["status"] == "OPEN"
    assert (
        client.post("/orders", headers=headers, json=payload).json["id"]
        == placed.json["id"]
    )
    assert (
        client.post(
            "/orders", headers=headers, json={**payload, "source_amount": "41"}
        ).status_code
        == 409
    )
    assert client.get("/orders", headers=other).json == []
    assert (
        client.post(f"/orders/{placed.json['id']}/cancel", headers=other).status_code
        == 404
    )
    account = next(
        a for a in client.get("/accounts", headers=owner).json if a["currency"] == "AIR"
    )
    assert (account["available"], account["reserved"]) == ("60.00000000", "40.00000000")
    canceled = client.post(f"/orders/{placed.json['id']}/cancel", headers=owner)
    assert canceled.status_code == 200 and canceled.json["status"] == "CANCELED"
    assert (
        client.post(f"/orders/{placed.json['id']}/cancel", headers=owner).status_code
        == 200
    )
    account = next(
        a for a in client.get("/accounts", headers=owner).json if a["currency"] == "AIR"
    )
    assert (account["available"], account["reserved"]) == ("100.00000000", "0.00000000")
    with Session(app.extensions["db_engine"]) as session:
        assert reconcile(session, account["id"])
    assert [
        event["kind"] for event in client.get("/activity", headers=owner).json[:2]
    ] == ["ORDER_CANCELED", "ORDER_PLACED"]


def test_parallel_orders_cannot_reserve_same_funds(app):
    client = app.test_client()
    headers = register(client, "order-race@example.test")
    client.post(
        "/demo/faucet", headers=headers, json={"currency": "AIR", "amount": "100"}
    )
    payload = {
        "source_currency": "AIR",
        "destination_currency": "SHOP",
        "source_amount": "80",
    }

    def place(key):
        return (
            app.test_client()
            .post("/orders", headers={**headers, "Idempotency-Key": key}, json=payload)
            .status_code
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert sorted(executor.map(place, ["parallel-1", "parallel-2"])) == [201, 409]
    account = next(
        a
        for a in client.get("/accounts", headers=headers).json
        if a["currency"] == "AIR"
    )
    assert (account["available"], account["reserved"]) == ("20.00000000", "80.00000000")
    with Session(app.extensions["db_engine"]) as session:
        assert reconcile(session, account["id"])


def test_partial_fill_cancellation_and_expiry_release_remainder(app):
    from decimal import Decimal
    from app.models import (
        Batch,
        CycleExecution,
        LedgerTransaction,
        Order,
        OrderFill,
        ReferenceVersion,
        Reservation,
    )
    from app.tasks import process_expired

    client = app.test_client()
    headers = register(client, "partial-order@example.test")
    client.post(
        "/demo/faucet", headers=headers, json={"currency": "AIR", "amount": "100"}
    )
    payload = {
        "source_currency": "AIR",
        "destination_currency": "SHOP",
        "source_amount": "100",
    }
    placed = client.post(
        "/orders", headers={**headers, "Idempotency-Key": "partial"}, json=payload
    ).json
    # Construct a committed partial fill with balanced ledger legs, as a batch will do.
    with Session(app.extensions["db_engine"]) as session, session.begin():
        order = session.get(Order, placed["id"])
        reservation = session.scalar(
            select(Reservation).where(Reservation.order_id == order.id)
        )
        source = session.get(Account, reservation.account_id)
        user_destination = session.scalar(
            select(Account).where(
                Account.user_id == order.user_id, Account.currency_code == "SHOP"
            )
        )
        platform_source = session.scalar(
            select(Account).where(
                Account.owner_key == "platform:exchange", Account.currency_code == "AIR"
            )
        )
        platform_destination = session.scalar(
            select(Account).where(
                Account.owner_key == "platform:exchange",
                Account.currency_code == "SHOP",
            )
        )
        source.reserved -= Decimal(30)
        reservation.remaining -= Decimal(30)
        order.remaining -= Decimal(30)
        order.status = "PARTIALLY_FILLED"
        platform_source.available += Decimal(30)
        user_destination.available += Decimal(60)
        platform_destination.available -= Decimal(60)
        tx = LedgerTransaction(kind="SIMULATED_TEST_FILL")
        session.add(tx)
        session.flush()
        for account, available, reserved in [
            (source, 0, -30),
            (platform_source, 30, 0),
            (user_destination, 60, 0),
            (platform_destination, -60, 0),
        ]:
            session.add(
                LedgerEntry(
                    transaction_id=tx.id,
                    account_id=account.id,
                    available_delta=Decimal(available),
                    reserved_delta=Decimal(reserved),
                )
            )
        version = session.scalar(
            select(ReferenceVersion)
            .where(ReferenceVersion.sealed.is_(True))
            .order_by(ReferenceVersion.id.desc())
        )
        batch = Batch(reference_version_id=version.id, status="SETTLED")
        session.add(batch)
        session.flush()
        cycle = CycleExecution(
            batch_id=batch.id,
            flow_numerator="60",
            flow_denominator="1",
            edge_count=2,
            status="SETTLED",
            transaction_id=tx.id,
        )
        session.add(cycle)
        session.flush()
        session.add(
            OrderFill(
                order_id=order.id,
                cycle_id=cycle.id,
                source_amount=Decimal(30),
                destination_amount=Decimal(60),
            )
        )
    updated = client.get("/orders", headers=headers).json[0]
    assert (
        updated["status"] == "PARTIALLY_FILLED"
        and updated["fills"][0]["source_amount"] == "30.00000000"
    )
    canceled = client.post(f"/orders/{placed['id']}/cancel", headers=headers).json
    assert canceled["status"] == "CANCELED" and canceled["remaining"] == "70.00000000"
    account = next(
        a
        for a in client.get("/accounts", headers=headers).json
        if a["currency"] == "AIR"
    )
    assert (account["available"], account["reserved"]) == ("70.00000000", "0.00000000")
    with Session(app.extensions["db_engine"]) as session:
        assert reconcile(session, account["id"])
    expiring = client.post(
        "/orders",
        headers={**headers, "Idempotency-Key": "expire"},
        json={**payload, "source_amount": "20"},
    ).json
    with Session(app.extensions["db_engine"]) as session, session.begin():
        session.execute(
            text(
                "UPDATE orders SET expires_at = now() - interval '1 second' WHERE id=:id"
            ),
            {"id": expiring["id"]},
        )
    assert process_expired(app.extensions["db_engine"]) >= 1
    assert (
        next(
            o
            for o in client.get("/orders", headers=headers).json
            if o["id"] == expiring["id"]
        )["status"]
        == "EXPIRED"
    )
    account = next(
        a
        for a in client.get("/accounts", headers=headers).json
        if a["currency"] == "AIR"
    )
    assert (account["available"], account["reserved"]) == ("70.00000000", "0.00000000")


def test_cancel_waits_for_selected_order_and_releases_updated_remainder(app):
    from decimal import Decimal
    from threading import Event
    from app.models import LedgerTransaction, Order, Reservation

    client = app.test_client()
    headers = register(client, "locked-cancel@example.test")
    client.post(
        "/demo/faucet", headers=headers, json={"currency": "AIR", "amount": "100"}
    )
    payload = {
        "source_currency": "AIR",
        "destination_currency": "SHOP",
        "source_amount": "100",
    }
    order_id = client.post(
        "/orders", headers={**headers, "Idempotency-Key": "locked"}, json=payload
    ).json["id"]
    started = Event()

    def cancel():
        started.set()
        return app.test_client().post(f"/orders/{order_id}/cancel", headers=headers)

    with ThreadPoolExecutor(max_workers=1) as executor:
        with Session(app.extensions["db_engine"]) as session, session.begin():
            order = session.scalar(
                select(Order).where(Order.id == order_id).with_for_update()
            )
            future = executor.submit(cancel)
            assert started.wait(2)
            assert not future.done()
            reservation = session.scalar(
                select(Reservation)
                .where(Reservation.order_id == order_id)
                .with_for_update()
            )
            source = session.get(Account, reservation.account_id)
            sink = session.scalar(
                select(Account).where(
                    Account.owner_key == "platform:exchange",
                    Account.currency_code == "AIR",
                )
            )
            source.reserved -= Decimal(30)
            reservation.remaining -= Decimal(30)
            order.remaining -= Decimal(30)
            order.status = "PARTIALLY_FILLED"
            sink.available += Decimal(30)
            tx = LedgerTransaction(kind="TEST_SELECTED_FILL")
            session.add(tx)
            session.flush()
            session.add_all(
                [
                    LedgerEntry(
                        transaction_id=tx.id,
                        account_id=source.id,
                        available_delta=Decimal(0),
                        reserved_delta=Decimal(-30),
                    ),
                    LedgerEntry(
                        transaction_id=tx.id,
                        account_id=sink.id,
                        available_delta=Decimal(30),
                        reserved_delta=Decimal(0),
                    ),
                ]
            )
        response = future.result(timeout=5)
    assert response.status_code == 200
    assert (
        response.json["status"] == "CANCELED"
        and response.json["remaining"] == "70.00000000"
    )
    account = next(
        a
        for a in client.get("/accounts", headers=headers).json
        if a["currency"] == "AIR"
    )
    assert (account["available"], account["reserved"]) == ("70.00000000", "0.00000000")
    with Session(app.extensions["db_engine"]) as session:
        assert reconcile(session, account["id"])


def test_parallel_order_retries_reserve_once(app):
    client = app.test_client()
    headers = register(client, "order-retry@example.test")
    client.post(
        "/demo/faucet", headers=headers, json={"currency": "AIR", "amount": "100"}
    )
    payload = {
        "source_currency": "AIR",
        "destination_currency": "SHOP",
        "source_amount": "60",
    }

    def place(_):
        response = app.test_client().post(
            "/orders",
            headers={**headers, "Idempotency-Key": "same-order"},
            json=payload,
        )
        return response.status_code, response.json["id"]

    with ThreadPoolExecutor(max_workers=5) as executor:
        results = list(executor.map(place, range(5)))
    assert sorted(status for status, _ in results) == [200, 200, 200, 200, 201]
    assert len({order_id for _, order_id in results}) == 1
    account = next(
        a
        for a in client.get("/accounts", headers=headers).json
        if a["currency"] == "AIR"
    )
    assert (account["available"], account["reserved"]) == ("40.00000000", "60.00000000")
    with Session(app.extensions["db_engine"]) as session:
        assert reconcile(session, account["id"])


def test_cancellation_of_due_order_expires_it(app):
    client = app.test_client()
    headers = register(client, "due-order@example.test")
    client.post(
        "/demo/faucet", headers=headers, json={"currency": "AIR", "amount": "100"}
    )
    payload = {
        "source_currency": "AIR",
        "destination_currency": "SHOP",
        "source_amount": "10",
    }
    order = client.post(
        "/orders", headers={**headers, "Idempotency-Key": "due"}, json=payload
    ).json
    with Session(app.extensions["db_engine"]) as session, session.begin():
        session.execute(
            text(
                "UPDATE orders SET expires_at = now() - interval '1 second' WHERE id=:id"
            ),
            {"id": order["id"]},
        )
    result = client.post(f"/orders/{order['id']}/cancel", headers=headers)
    assert result.status_code == 200 and result.json["status"] == "EXPIRED"
    account = next(
        a
        for a in client.get("/accounts", headers=headers).json
        if a["currency"] == "AIR"
    )
    assert (account["available"], account["reserved"]) == ("100.00000000", "0.00000000")


def test_private_history_pagination(app):
    client = app.test_client()
    headers = register(client, "pagination@example.test")
    for _ in range(3):
        assert (
            client.post(
                "/demo/faucet",
                headers=headers,
                json={"currency": "AIR", "amount": "100"},
            ).status_code
            == 201
        )
    first = client.get("/activity?limit=2", headers=headers)
    assert first.status_code == 200 and len(first.json) == 2
    cursor = first.headers["X-Next-Cursor"]
    second = client.get(f"/activity?limit=2&before={cursor}", headers=headers)
    assert len(second.json) == 1 and "X-Next-Cursor" not in second.headers
    assert set(item["id"] for item in first.json).isdisjoint(
        item["id"] for item in second.json
    )
    account_id = next(
        a["id"]
        for a in client.get("/accounts", headers=headers).json
        if a["currency"] == "AIR"
    )
    page = client.get(f"/accounts/{account_id}/ledger?limit=2", headers=headers)
    assert len(page.json) == 2 and "X-Next-Cursor" in page.headers
    assert client.get("/activity?limit=0", headers=headers).status_code == 400
    assert client.get("/orders?before=abc", headers=headers).status_code == 400
