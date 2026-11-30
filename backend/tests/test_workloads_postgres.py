from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.batches import run_batch
from app.models import Account, LedgerEntry, Order
from app.workloads import process_run
from test_ledger_postgres import app, database, register  # noqa: F401


def create(client, headers, config):
    with patch("app.tasks.celery.send_task"):
        response = client.post("/demo/benchmarks", headers=headers, json=config)
    assert response.status_code == 202
    return response.json["id"]


def test_synthetic_is_isolated_and_private(app):  # noqa: F811
    client = app.test_client()
    owner = register(client, "benchmark-owner@example.test")
    other = register(client, "benchmark-other@example.test")
    engine = app.extensions["db_engine"]
    with Session(engine) as session:
        before = tuple(
            session.scalar(select(func.count(model.id)))
            for model in (Account, Order, LedgerEntry)
        )
    config = {
        "mode": "synthetic",
        "seed": 42,
        "orders": 20,
        "currencies": 4,
        "max_points": 10,
    }
    run_id = create(client, owner, config)
    assert client.get(f"/demo/benchmarks/{run_id}", headers=other).status_code == 404
    assert (
        client.post(f"/demo/benchmarks/{run_id}/cancel", headers=other).status_code
        == 404
    )
    process_run(engine, run_id)
    run = client.get(f"/demo/benchmarks/{run_id}", headers=owner).json
    assert run["status"] == "COMPLETED"
    results = run["result"]["results"]
    assert {r["algorithm"] for r in results} == {"dinic", "simple_cycle", "direct_pair"}
    assert all(
        r["correct"] and r["input_fingerprint"] == run["result"]["fingerprint"]
        for r in results
    )
    with Session(engine) as session:
        assert (
            tuple(
                session.scalar(select(func.count(model.id)))
                for model in (Account, Order, LedgerEntry)
            )
            == before
        )
    assert (
        client.post(
            "/demo/benchmarks",
            headers=owner,
            json={"mode": "synthetic", "orders": 1001},
        ).status_code
        == 400
    )


def test_funded_run_uses_ledger_and_reservations(app):  # noqa: F811
    client = app.test_client()
    headers = register(client, "load-owner@example.test")
    engine = app.extensions["db_engine"]
    run_id = create(
        client,
        headers,
        {"mode": "funded", "orders": 3, "orders_per_second": 20, "amount": "100"},
    )
    process_run(engine, run_id)
    run = client.get(f"/demo/benchmarks/{run_id}", headers=headers).json
    assert run["status"] == "COMPLETED", run
    assert run["funded"]["generated"] == 3
    assert all(
        o["remaining"] == o["offered"] and o["status"] == "OPEN"
        for o in run["funded"]["orders"]
    )
    with Session(engine) as session:
        for item in run["funded"]["orders"]:
            order = session.get(Order, item["id"])
            account = session.scalar(
                select(Account).where(
                    Account.user_id == order.user_id,
                    Account.currency_code == order.source_currency,
                )
            )
            assert account.available == 0 and account.reserved == order.offered
            assert (
                session.scalar(
                    select(func.count(LedgerEntry.id)).where(
                        LedgerEntry.account_id == account.id
                    )
                )
                >= 2
            )

    run_batch(engine)
    settled = client.get(f"/demo/benchmarks/{run_id}", headers=headers).json
    assert settled["funded"]["fills"] >= 3
    assert all(
        o["status"] in ("FILLED", "PARTIALLY_FILLED")
        for o in settled["funded"]["orders"]
    )


def test_pending_and_running_cancellation(app):  # noqa: F811
    client = app.test_client()
    headers = register(client, "cancel-workload@example.test")
    engine = app.extensions["db_engine"]
    config = {"mode": "synthetic", "orders": 30}
    pending = create(client, headers, config)
    assert (
        client.post(f"/demo/benchmarks/{pending}/cancel", headers=headers).json[
            "status"
        ]
        == "CANCELED"
    )
    process_run(engine, pending)
    assert (
        client.get(f"/demo/benchmarks/{pending}", headers=headers).json["status"]
        == "CANCELED"
    )
    running = create(client, headers, config)
    entered, release = Event(), Event()
    from app.benchmarks import compare

    def delayed(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return compare(*args, **kwargs)

    with (
        patch("app.workloads.compare", side_effect=delayed),
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        future = pool.submit(process_run, engine, running)
        assert entered.wait(10)
        assert (
            client.post(f"/demo/benchmarks/{running}/cancel", headers=headers).json[
                "status"
            ]
            == "CANCEL_REQUESTED"
        )
        release.set()
        future.result(timeout=10)
    assert (
        client.get(f"/demo/benchmarks/{running}", headers=headers).json["status"]
        == "CANCELED"
    )
