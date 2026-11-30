"""End-to-end batch tests against isolated PostgreSQL databases."""

from unittest.mock import patch

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.batches import LOCK_KEY, run_batch
from app.models import Batch, BatchOrder, CycleExecution, LedgerEntry, Order
from app.routes import reconcile
from test_ledger_postgres import app, database, register  # noqa: F401


def setup_cycle(app, prefix, legs):  # noqa: F811
    client = app.test_client()
    headers = []
    orders = []
    for i, (source, destination, amount) in enumerate(legs):
        auth = register(client, f"{prefix}-{i}@example.test")
        assert (
            client.post(
                "/demo/faucet", headers=auth, json={"currency": source, "amount": "100"}
            ).status_code
            == 201
        )
        response = client.post(
            "/orders",
            headers={**auth, "Idempotency-Key": f"{prefix}-{i}"},
            json={
                "source_currency": source,
                "destination_currency": destination,
                "source_amount": amount,
            },
        )
        assert response.status_code == 201
        headers.append(auth)
        orders.append(response.json["id"])
    return client, headers, orders


def test_three_currency_cycle_commits_all_legs(app):  # noqa: F811
    client, headers, order_ids = setup_cycle(
        app,
        "cycle",
        [("AIR", "SHOP", "3"), ("SHOP", "STAY", "6"), ("STAY", "AIR", "2")],
    )
    before = client.get("/market/graph", headers=headers[0]).json
    assert before["queue_depth"] == 3
    assert {(edge["source"], edge["destination"]) for edge in before["edges"]} == {
        ("AIR", "SHOP"),
        ("SHOP", "STAY"),
        ("STAY", "AIR"),
    }
    batch_id = run_batch(app.extensions["db_engine"])
    with Session(app.extensions["db_engine"]) as session:
        batch = session.get(Batch, batch_id)
        assert batch.status == "COMPLETED"
        assert (
            len(
                session.scalars(
                    select(BatchOrder).where(BatchOrder.batch_id == batch_id)
                ).all()
            )
            == 3
        )
        cycles = session.scalars(
            select(CycleExecution).where(CycleExecution.batch_id == batch_id)
        ).all()
        assert len(cycles) == 1 and cycles[0].edge_count == 3
        entries = session.scalars(
            select(LedgerEntry).where(
                LedgerEntry.transaction_id == cycles[0].transaction_id
            )
        ).all()
        assert len(entries) == 6 and all(
            reconcile(session, entry.account_id) for entry in entries
        )
        assert all(
            session.get(Order, order_id).status == "FILLED" for order_id in order_ids
        )
    first = {a["currency"]: a for a in client.get("/accounts", headers=headers[0]).json}
    assert (
        first["AIR"]["available"],
        first["AIR"]["reserved"],
        first["SHOP"]["available"],
    ) == ("97.00000000", "0.00000000", "6.00000000")
    assert (
        client.get("/orders", headers=headers[0]).json[0]["fills"][0][
            "destination_amount"
        ]
        == "6.00000000"
    )
    processing = client.get("/batches", headers=headers[0]).json
    assert processing["queue_depth"] == 0
    assert processing["batches"][0]["id"] == batch_id
    assert processing["batches"][0]["duration_seconds"] >= 0
    details = client.get(f"/batches/{batch_id}", headers=headers[0]).json
    assert details["selections"][0]["source"] == "AIR"
    assert details["selections"][0]["source_flow"] == {
        "numerator": "6",
        "denominator": "1",
    }
    assert len(details["selections"][0]["decomposition"]) == 1
    cycle_id = details["cycles"][0]["id"]
    assert (
        len(client.get(f"/cycles/{cycle_id}", headers=headers[0]).json["own_fills"])
        == 1
    )
    stranger = register(client, "cycle-observer@example.test")
    assert client.get(f"/cycles/{cycle_id}", headers=stranger).json["own_fills"] == []
    event = next(
        event
        for event in client.get("/activity", headers=headers[0]).json
        if event["kind"] == "ORDER_FILLED"
    )
    assert client.get(f"/activity/{event['id']}", headers=stranger).status_code == 404
    private = client.get(f"/activity/{event['id']}", headers=headers[0]).json
    assert private["cycle_id"] == cycle_id and len(private["ledger"]) == 2


def test_individual_precision_dust_is_not_combined(app):  # noqa: F811
    client = app.test_client()
    a = register(client, "dust-a@example.test")
    b = register(client, "dust-b@example.test")
    client.post("/demo/faucet", headers=a, json={"currency": "AIR", "amount": "100"})
    client.post("/demo/faucet", headers=b, json={"currency": "STAY", "amount": "100"})

    def place(auth, key, source, destination, amount):
        result = client.post(
            "/orders",
            headers={**auth, "Idempotency-Key": key},
            json={
                "source_currency": source,
                "destination_currency": destination,
                "source_amount": amount,
            },
        )
        assert result.status_code == 201
        return result.json["id"]

    one = place(a, "dust-1", "AIR", "STAY", "0.00000001")
    two = place(a, "dust-2", "AIR", "STAY", "0.00000002")
    returning = place(b, "dust-return", "STAY", "AIR", "0.00000002")
    first_batch = run_batch(app.extensions["db_engine"])
    with Session(app.extensions["db_engine"]) as session:
        assert (
            session.scalars(
                select(CycleExecution).where(CycleExecution.batch_id == first_batch)
            ).all()
            == []
        )
    fillable = place(a, "dust-3", "AIR", "STAY", "0.00000003")
    run_batch(app.extensions["db_engine"])
    with Session(app.extensions["db_engine"]) as session:
        assert [
            session.get(Order, i).status for i in [one, two, fillable, returning]
        ] == ["OPEN", "OPEN", "FILLED", "FILLED"]
    for order_id in (one, two):
        assert client.post(f"/orders/{order_id}/cancel", headers=a).status_code == 200


def test_advisory_lock_prevents_overlapping_batches(app):  # noqa: F811
    engine = app.extensions["db_engine"]
    with engine.connect() as connection:
        assert connection.scalar(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_KEY}
        )
        connection.commit()
        assert run_batch(engine) is None
        connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})
        connection.commit()


def test_failure_after_cycle_writes_rolls_back_every_leg(app):  # noqa: F811
    import app.batches as batches

    client, headers, order_ids = setup_cycle(
        app,
        "failure",
        [("AIR", "SHOP", "3"), ("SHOP", "STAY", "6"), ("STAY", "AIR", "2")],
    )
    original = batches.settle_cycle

    def fail_after_writes(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("injected failure")

    with patch.object(batches, "settle_cycle", side_effect=fail_after_writes):
        batch_id = run_batch(app.extensions["db_engine"], max_failures=1)
    with Session(app.extensions["db_engine"]) as session:
        assert session.get(Batch, batch_id).status == "PARTIAL_FAILURE"
        assert (
            session.scalars(
                select(CycleExecution).where(CycleExecution.batch_id == batch_id)
            ).all()
            == []
        )
        assert all(
            session.get(Order, order_id).status == "OPEN" for order_id in order_ids
        )
    for auth in headers:
        assert all(
            event["kind"] != "ORDER_FILLED"
            for event in client.get("/activity", headers=auth).json
        )
    for auth, order_id in zip(headers, order_ids):
        assert (
            client.post(f"/orders/{order_id}/cancel", headers=auth).status_code == 200
        )


def test_batch_freezes_orders_and_rates_during_processing(app):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import app.batches as batches
    from app.models import ReferenceValue, ReferenceVersion

    client, first_headers, first_ids = setup_cycle(
        app,
        "snapshot-first",
        [("AIR", "SHOP", "3"), ("SHOP", "STAY", "6"), ("STAY", "AIR", "2")],
    )
    engine = app.extensions["db_engine"]
    captured, proceed = Event(), Event()
    original = batches.plan_input
    seen = False

    def paused_plan(*args):
        nonlocal seen
        if not seen:
            seen = True
            captured.set()
            assert proceed.wait(15)
        return original(*args)

    with (
        patch.object(batches, "plan_input", side_effect=paused_plan),
        ThreadPoolExecutor(max_workers=1) as executor,
    ):
        future = executor.submit(run_batch, engine)
        assert captured.wait(10)
        try:
            with Session(engine) as session, session.begin():
                version = ReferenceVersion(sealed=False)
                session.add(version)
                session.flush()
                for code, value in [("AIR", "3"), ("SHOP", "1"), ("STAY", "3")]:
                    session.add(
                        ReferenceValue(
                            version_id=version.id, currency_code=code, value=value
                        )
                    )
                session.flush()
                version.sealed = True
                new_version_id = version.id
            graph = client.get("/market/graph", headers=first_headers[0]).json
            assert graph["reference_version"] == new_version_id
            assert graph["active_batch"] is not None
            assert graph["displayed_batch_reference_version"] != new_version_id
            assert graph["displayed_batch_reference_values"]["AIR"] == {
                "numerator": "2",
                "denominator": "1",
            }
            _, _, second_ids = setup_cycle(
                app,
                "snapshot-second",
                [("AIR", "SHOP", "2"), ("SHOP", "STAY", "6"), ("STAY", "AIR", "2")],
            )
        finally:
            proceed.set()
        first_batch = future.result(timeout=20)
    with Session(engine) as session:
        assert session.get(Batch, first_batch).reference_version_id != new_version_id
        assert [session.get(Order, order_id).status for order_id in first_ids] == [
            "FILLED"
        ] * 3
        assert [session.get(Order, order_id).status for order_id in second_ids] == [
            "OPEN"
        ] * 3
        snapshot_ids = set(
            session.scalars(
                select(BatchOrder.order_id).where(BatchOrder.batch_id == first_batch)
            )
        )
        assert set(second_ids).isdisjoint(snapshot_ids)
    second_batch = run_batch(engine)
    with Session(engine) as session:
        assert session.get(Batch, second_batch).reference_version_id == new_version_id
        assert [session.get(Order, order_id).status for order_id in second_ids] == [
            "FILLED"
        ] * 3


def test_shared_edge_capacity_is_allocated_once(app):  # noqa: F811
    # The preceding snapshot test sets AIR=3, SHOP=1, STAY=3.
    _, _, ids = setup_cycle(
        app,
        "shared",
        [
            ("AIR", "SHOP", "1"),
            ("AIR", "SHOP", "1"),
            ("SHOP", "AIR", "3"),
            ("SHOP", "STAY", "3"),
            ("STAY", "AIR", "1"),
        ],
    )
    batch_id = run_batch(app.extensions["db_engine"])
    with Session(app.extensions["db_engine"]) as session:
        cycles = session.scalars(
            select(CycleExecution).where(CycleExecution.batch_id == batch_id)
        ).all()
        assert len(cycles) == 2
        assert [session.get(Order, order_id).status for order_id in ids] == [
            "FILLED"
        ] * 5
        assert all(
            reconcile(session, entry.account_id)
            for cycle in cycles
            for entry in session.scalars(
                select(LedgerEntry).where(
                    LedgerEntry.transaction_id == cycle.transaction_id
                )
            )
        )


def test_cancellation_before_cycle_lock_replans_without_partial_commit(app):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import app.batches as batches

    client, headers, ids = setup_cycle(
        app,
        "cancel-race",
        [("AIR", "SHOP", "2"), ("SHOP", "STAY", "6"), ("STAY", "AIR", "2")],
    )
    ready, resume = Event(), Event()
    original = batches.settle_cycle

    def pause(*args, **kwargs):
        ready.set()
        assert resume.wait(10)
        return original(*args, **kwargs)

    with (
        patch.object(batches, "settle_cycle", side_effect=pause),
        ThreadPoolExecutor(max_workers=1) as executor,
    ):
        future = executor.submit(run_batch, app.extensions["db_engine"])
        assert ready.wait(10)
        try:
            assert (
                client.post(f"/orders/{ids[0]}/cancel", headers=headers[0]).status_code
                == 200
            )
        finally:
            resume.set()
        batch_id = future.result(timeout=15)
    with Session(app.extensions["db_engine"]) as session:
        assert session.get(Batch, batch_id).status == "COMPLETED"
        assert (
            session.scalars(
                select(CycleExecution).where(CycleExecution.batch_id == batch_id)
            ).all()
            == []
        )
        assert [session.get(Order, i).status for i in ids] == [
            "CANCELED",
            "OPEN",
            "OPEN",
        ]
    for auth, order_id in zip(headers[1:], ids[1:]):
        assert (
            client.post(f"/orders/{order_id}/cancel", headers=auth).status_code == 200
        )


def test_credit_during_cycle_planning_is_not_overwritten(app):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, get_ident
    from sqlalchemy import event

    client, headers, _ = setup_cycle(
        app,
        "credit-race",
        [("AIR", "SHOP", "2"), ("SHOP", "STAY", "6"), ("STAY", "AIR", "2")],
    )
    engine = app.extensions["db_engine"]
    before_lock, proceed = Event(), Event()
    worker_id = []

    def intercept(conn, cursor, statement, parameters, context, executemany):
        if (
            worker_id
            and get_ident() == worker_id[0]
            and "accounts.id IN" in statement
            and "FOR UPDATE" in statement
        ):
            before_lock.set()
            assert proceed.wait(10)

    def run():
        worker_id.append(get_ident())
        return run_batch(engine)

    event.listen(engine, "before_cursor_execute", intercept)
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(run)
            assert before_lock.wait(10)
            try:
                assert (
                    client.post(
                        "/demo/faucet",
                        headers=headers[0],
                        json={"currency": "SHOP", "amount": "100"},
                    ).status_code
                    == 201
                )
            finally:
                proceed.set()
            batch_id = future.result(timeout=15)
    finally:
        event.remove(engine, "before_cursor_execute", intercept)
    destination = next(
        account
        for account in client.get("/accounts", headers=headers[0]).json
        if account["currency"] == "SHOP"
    )
    assert destination["available"] == "106.00000000"
    with Session(engine) as session:
        assert session.get(Batch, batch_id).status == "COMPLETED"
        assert reconcile(session, destination["id"])


def test_self_matching_records_all_fills_without_losing_balance(app):  # noqa: F811
    client = app.test_client()
    auth = register(client, "self-match@example.test")
    legs = [("AIR", "SHOP", "2"), ("SHOP", "STAY", "6"), ("STAY", "AIR", "2")]
    for index, (source, destination, amount) in enumerate(legs):
        client.post(
            "/demo/faucet", headers=auth, json={"currency": source, "amount": "100"}
        )
        response = client.post(
            "/orders",
            headers={**auth, "Idempotency-Key": f"self-{index}"},
            json={
                "source_currency": source,
                "destination_currency": destination,
                "source_amount": amount,
            },
        )
        assert response.status_code == 201
    batch_id = run_batch(app.extensions["db_engine"])
    accounts = client.get("/accounts", headers=auth).json
    assert all(
        account["available"] == "100.00000000" and account["reserved"] == "0.00000000"
        for account in accounts
    )
    assert all(
        order["status"] == "FILLED" and len(order["fills"]) == 1
        for order in client.get("/orders", headers=auth).json
    )
    with Session(app.extensions["db_engine"]) as session:
        cycle = session.scalar(
            select(CycleExecution).where(CycleExecution.batch_id == batch_id)
        )
        entries = session.scalars(
            select(LedgerEntry).where(
                LedgerEntry.transaction_id == cycle.transaction_id
            )
        ).all()
        assert len(entries) == 3 and all(
            reconcile(session, entry.account_id) for entry in entries
        )


def test_interrupted_batch_recovers_without_repeating_committed_cycle(app):  # noqa: F811
    from algorithm.matching import settle_selected
    from app.batches import capture, plan_input, settle_cycle

    _, _, ids = setup_cycle(
        app,
        "restart",
        [
            ("AIR", "SHOP", "1"),
            ("SHOP", "AIR", "3"),
            ("AIR", "STAY", "1"),
            ("STAY", "AIR", "1"),
        ],
    )
    engine = app.extensions["db_engine"]
    old_batch = capture(engine)
    flow_orders, values = plan_input(engine, old_batch)
    selected, cycles = settle_selected(flow_orders, values)
    assert selected[1] and len(cycles) == 2
    with Session(engine) as session, session.begin():
        settle_cycle(session, old_batch, *cycles[0], values)
    next_batch = run_batch(engine)
    with Session(engine) as session:
        assert session.get(Batch, old_batch).status == "INTERRUPTED"
        assert session.get(Batch, next_batch).status == "COMPLETED"
        assert [session.get(Order, order_id).status for order_id in ids] == [
            "FILLED"
        ] * 4
        assert (
            len(
                session.scalars(
                    select(CycleExecution).where(CycleExecution.batch_id == old_batch)
                ).all()
            )
            == 1
        )
        assert (
            len(
                session.scalars(
                    select(CycleExecution).where(CycleExecution.batch_id == next_batch)
                ).all()
            )
            == 1
        )


def test_demo_reference_editor_creates_sealed_complete_version(app):  # noqa: F811
    from app import create_app

    client = app.test_client()
    auth = register(client, "editor@example.test")
    previous = client.get("/rates", headers=auth).json["reference_version"]
    assert (
        client.post(
            "/demo/reference-values",
            headers=auth,
            json={"values": {"AIR": "0", "SHOP": "1", "STAY": "3"}},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/demo/reference-values", headers=auth, json={"values": {"AIR": "2"}}
        ).status_code
        == 400
    )
    result = client.post(
        "/demo/reference-values",
        headers=auth,
        json={"values": {"AIR": "4", "SHOP": "1", "STAY": "3"}},
    )
    assert result.status_code == 201 and result.json["reference_version"] > previous
    rates = client.get("/rates", headers=auth).json
    assert rates["reference_version"] == result.json["reference_version"]
    assert rates["values"]["AIR"] == {"numerator": "4", "denominator": "1"}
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
            "/demo/reference-values",
            headers=auth,
            json={"values": {"AIR": "4", "SHOP": "1", "STAY": "3"}},
        )
        .status_code
        == 404
    )
