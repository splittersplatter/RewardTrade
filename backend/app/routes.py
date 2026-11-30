"""Authentication and demo ledger endpoints."""

from decimal import Decimal
from functools import wraps

from flask import Blueprint, abort, current_app, g, jsonify, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from werkzeug.security import check_password_hash, generate_password_hash

from app.models import (
    Account,
    ActivityEvent,
    Currency,
    LedgerEntry,
    LedgerTransaction,
    User,
)

api = Blueprint("api", __name__)


def pagination(default=100):
    raw_limit = request.args.get("limit", str(default))
    raw_before = request.args.get("before")
    if (
        not raw_limit.isascii()
        or not raw_limit.isdigit()
        or not 1 <= int(raw_limit) <= 100
    ):
        abort(400, "limit must be an integer from 1 to 100")
    if raw_before is not None and (
        not raw_before.isascii() or not raw_before.isdigit() or int(raw_before) <= 0
    ):
        abort(400, "before must be a positive integer cursor")
    return int(raw_limit), int(raw_before) if raw_before is not None else None


def paged_response(items, limit, serialize):
    response = jsonify([serialize(item) for item in items[:limit]])
    if len(items) > limit:
        response.headers["X-Next-Cursor"] = str(items[limit - 1].id)
    return response


def serializer():
    return URLSafeTimedSerializer(
        current_app.config["TOKEN_SECRET"], salt="rewardtrade-auth"
    )


def authenticated(fn):
    @wraps(fn)
    def decorated(*args, **kwargs):
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            abort(401, "Authentication required")
        try:
            user_id = serializer().loads(
                header[7:], max_age=current_app.config["TOKEN_TTL_SECONDS"]
            )
        except (BadSignature, SignatureExpired):
            abort(401, "Invalid or expired token")
        if not isinstance(user_id, int) or isinstance(user_id, bool):
            abort(401, "Invalid token")
        with Session(current_app.extensions["db_engine"]) as session:
            if session.get(User, user_id) is None:
                abort(401, "Invalid token")
        g.user_id = user_id
        return fn(*args, **kwargs)

    return decorated


def credentials():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400, "JSON object required")
    email, password = data.get("email"), data.get("password")
    if not isinstance(email, str) or not isinstance(password, str):
        abort(400, "Email and password are required")
    email = email.strip().lower()
    if (
        len(email) > 254
        or email.count("@") != 1
        or any(not part for part in email.split("@"))
        or len(password) < 8
        or len(password) > 256
    ):
        abort(400, "A valid email and password of 8–256 characters are required")
    return email, password


def token(user):
    return {
        "token": serializer().dumps(user.id),
        "user": {"id": user.id, "email": user.email},
        "expires_in": current_app.config["TOKEN_TTL_SECONDS"],
    }


@api.post("/auth/register")
def register():
    email, password = credentials()
    try:
        with Session(current_app.extensions["db_engine"]) as session, session.begin():
            user = User(email=email, password_hash=generate_password_hash(password))
            session.add(user)
            session.flush()
            for currency in session.scalars(select(Currency).order_by(Currency.code)):
                session.add(
                    Account(
                        owner_type="USER",
                        owner_key=f"user:{user.id}",
                        user_id=user.id,
                        currency_code=currency.code,
                        available=Decimal(0),
                        reserved=Decimal(0),
                    )
                )
            result = token(user)
    except IntegrityError:
        abort(409, "Unable to register with these details")
    return jsonify(result), 201


@api.post("/auth/login")
def login():
    email, password = credentials()
    with Session(current_app.extensions["db_engine"]) as session:
        user = session.scalar(select(User).where(User.email == email))
        if user is None or not check_password_hash(user.password_hash, password):
            abort(401, "Invalid email or password")
        return jsonify(token(user))


@api.get("/auth/me")
@authenticated
def me():
    with Session(current_app.extensions["db_engine"]) as session:
        user = session.get(User, g.user_id)
        return jsonify(id=user.id, email=user.email)


@api.get("/accounts")
@authenticated
def accounts():
    with Session(current_app.extensions["db_engine"]) as session:
        items = session.scalars(
            select(Account)
            .where(Account.user_id == g.user_id)
            .order_by(Account.currency_code)
        )
        return jsonify(
            [
                {
                    "id": a.id,
                    "currency": a.currency_code,
                    "available": format(a.available, "f"),
                    "reserved": format(a.reserved, "f"),
                }
                for a in items
            ]
        )


@api.get("/accounts/<int:account_id>/ledger")
@authenticated
def ledger(account_id):
    limit, before = pagination()
    with Session(current_app.extensions["db_engine"]) as session:
        account = session.get(Account, account_id)
        if account is None or account.user_id != g.user_id:
            abort(404, "Account not found")
        query = (
            select(LedgerEntry, LedgerTransaction)
            .join(LedgerTransaction)
            .where(LedgerEntry.account_id == account.id)
            .order_by(LedgerEntry.id.desc())
        )
        if before is not None:
            query = query.where(LedgerEntry.id < before)
        rows = session.execute(query.limit(limit + 1)).all()
        response = jsonify(
            [
                {
                    "id": e.id,
                    "transaction_id": t.id,
                    "kind": t.kind,
                    "created_at": t.created_at.isoformat(),
                    "available_delta": format(e.available_delta, "f"),
                    "reserved_delta": format(e.reserved_delta, "f"),
                }
                for e, t in rows[:limit]
            ]
        )
        if len(rows) > limit:
            response.headers["X-Next-Cursor"] = str(rows[limit - 1][0].id)
        return response


@api.post("/demo/faucet")
@authenticated
def faucet():
    if not current_app.config["DEMO_MODE"]:
        abort(404, "Not found")
    data = request.get_json(silent=True)
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("currency"), str)
        or not isinstance(data.get("amount"), str)
        or data.get("amount") not in current_app.config["FAUCET_PRESETS"]
    ):
        abort(400, "Currency and a valid preset amount are required")
    currency = data["currency"]
    amount = Decimal(data["amount"])
    from app.demo import issue
    from app.exchange import ExchangeError

    try:
        with Session(current_app.extensions["db_engine"]) as session, session.begin():
            result = issue(session, g.user_id, currency, amount)
    except ExchangeError as exc:
        abort(exc.status, str(exc))
    return jsonify(result), 201


@api.get("/activity")
@authenticated
def activity():
    limit, before = pagination()
    with Session(current_app.extensions["db_engine"]) as session:
        query = (
            select(ActivityEvent)
            .where(ActivityEvent.user_id == g.user_id)
            .order_by(ActivityEvent.id.desc())
        )
        if before is not None:
            query = query.where(ActivityEvent.id < before)
        events = session.scalars(query.limit(limit + 1)).all()
        return paged_response(
            events,
            limit,
            lambda event: {
                "id": event.id,
                "kind": event.kind,
                "transaction_id": event.transaction_id,
                "order_id": event.order_id,
                "created_at": event.created_at.isoformat(),
            },
        )


def reconcile(session, account_id):
    row = session.execute(
        select(
            Account.available,
            Account.reserved,
            func.coalesce(func.sum(LedgerEntry.available_delta), 0),
            func.coalesce(func.sum(LedgerEntry.reserved_delta), 0),
        )
        .outerjoin(LedgerEntry, LedgerEntry.account_id == Account.id)
        .where(Account.id == account_id)
        .group_by(Account.id)
    ).one_or_none()
    return row is not None and (row[0], row[1]) == (row[2], row[3])


@api.post("/exchanges/quote")
@authenticated
def exchange_quote():
    from app.exchange import ExchangeError, parse_request, quote

    try:
        source, destination, amount = parse_request(request.get_json(silent=True))
        with Session(current_app.extensions["db_engine"]) as session:
            result = quote(session, source, destination, amount)
        return jsonify(result)
    except ExchangeError as exc:
        abort(exc.status, str(exc))


@api.post("/exchanges")
@authenticated
def exchange_confirm():
    from app.exchange import ExchangeError, execute, parse_request

    try:
        data = request.get_json(silent=True)
        source, destination, amount = parse_request(data)
        key = request.headers.get("Idempotency-Key", "")
        if not key or len(key) > 128 or not key.isascii() or not key.isprintable():
            raise ExchangeError(
                "A printable Idempotency-Key of at most 128 characters is required"
            )
        version = data.get("reference_version")
        if not isinstance(version, int) or isinstance(version, bool) or version <= 0:
            raise ExchangeError("A quoted reference_version is required")
        with Session(current_app.extensions["db_engine"]) as session, session.begin():
            result, replay = execute(
                session, g.user_id, key, source, destination, amount, version
            )
        # The durable activity row commits before this best-effort wakeup. Consumers
        # refetch authoritative state, so a missed or duplicated wakeup is harmless.
        event_id = result.pop("_event_id", None)
        if (
            event_id is not None
            and current_app.extensions["db_engine"].dialect.name == "postgresql"
        ):
            try:
                with current_app.extensions["db_engine"].begin() as connection:
                    connection.execute(
                        text("SELECT pg_notify('rewardtrade_events', :event_id)"),
                        {"event_id": str(event_id)},
                    )
            except Exception:
                current_app.logger.warning(
                    "Could not publish exchange wakeup for activity %s",
                    event_id,
                    exc_info=True,
                )
        return jsonify(result), 200 if replay else 201
    except ExchangeError as exc:
        abort(exc.status, str(exc))


@api.post("/orders/estimate")
@authenticated
def order_estimate():
    from app.exchange import ExchangeError, parse_request
    from app.orders import snapshot_estimate

    try:
        source, destination, amount = parse_request(request.get_json(silent=True))
        with Session(current_app.extensions["db_engine"]) as session:
            result = snapshot_estimate(session, source, destination, amount)
        result["notice"] = (
            "This is an estimate. The current batch rate applies at execution."
        )
        return jsonify(result)
    except ExchangeError as exc:
        abort(exc.status, str(exc))


@api.post("/orders")
@authenticated
def order_create():
    from app.exchange import ExchangeError, parse_request
    from app.orders import place, represent

    try:
        source, destination, amount = parse_request(request.get_json(silent=True))
        key = request.headers.get("Idempotency-Key", "")
        if not key or len(key) > 128 or not key.isascii() or not key.isprintable():
            raise ExchangeError(
                "A printable Idempotency-Key of at most 128 characters is required"
            )
        with Session(current_app.extensions["db_engine"]) as session, session.begin():
            order, replay = place(
                session,
                g.user_id,
                source,
                destination,
                amount,
                key,
                current_app.config["ORDER_TTL_SECONDS"],
            )
            result = represent(session, order)
        return jsonify(result), 200 if replay else 201
    except ExchangeError as exc:
        abort(exc.status, str(exc))


@api.get("/orders")
@authenticated
def order_list():
    from app.models import Order
    from app.orders import represent

    limit, before = pagination()
    with Session(current_app.extensions["db_engine"]) as session:
        query = (
            select(Order).where(Order.user_id == g.user_id).order_by(Order.id.desc())
        )
        if before is not None:
            query = query.where(Order.id < before)
        orders = session.scalars(query.limit(limit + 1)).all()
        return paged_response(orders, limit, lambda order: represent(session, order))


@api.post("/orders/<int:order_id>/cancel")
@authenticated
def order_cancel(order_id):
    from app.models import Order
    from app.orders import release_locked, represent

    with Session(current_app.extensions["db_engine"]) as session, session.begin():
        order = session.scalar(
            select(Order)
            .where(Order.id == order_id, Order.user_id == g.user_id)
            .with_for_update()
        )
        if order is None:
            abort(404, "Order not found")
        if order.status == "CANCELED":
            return jsonify(represent(session, order))
        status = (
            "EXPIRED"
            if order.expires_at <= session.scalar(select(func.now()))
            else "CANCELED"
        )
        if not release_locked(session, order, status):
            abort(409, "Order is no longer open")
        return jsonify(represent(session, order))


@api.get("/batches")
@authenticated
def batch_status():
    from datetime import datetime, timezone
    from app.models import Batch, CycleExecution, Order
    from app.orders import OPEN

    limit, before = pagination(default=20)
    with Session(current_app.extensions["db_engine"]) as session:
        queue_depth = session.scalar(
            select(func.count(Order.id)).where(
                Order.status.in_(OPEN),
                Order.remaining > 0,
                Order.expires_at > func.now(),
            )
        )
        query = select(Batch).order_by(Batch.id.desc())
        if before is not None:
            query = query.where(Batch.id < before)
        batches = session.scalars(query.limit(limit + 1)).all()
        now = datetime.now(timezone.utc)
        return jsonify(
            queue_depth=queue_depth,
            next_cursor=batches[limit - 1].id if len(batches) > limit else None,
            batches=[
                {
                    "id": batch.id,
                    "status": batch.status,
                    "reference_version": batch.reference_version_id,
                    "started_at": batch.started_at.isoformat(),
                    "finished_at": batch.finished_at.isoformat()
                    if batch.finished_at
                    else None,
                    "duration_seconds": max(
                        0,
                        ((batch.finished_at or now) - batch.started_at).total_seconds(),
                    ),
                    "settled_cycles": session.scalar(
                        select(func.count(CycleExecution.id)).where(
                            CycleExecution.batch_id == batch.id,
                            CycleExecution.status == "SETTLED",
                        )
                    ),
                }
                for batch in batches[:limit]
            ],
        )


@api.get("/currencies")
@authenticated
def currencies_list():
    with Session(current_app.extensions["db_engine"]) as session:
        return jsonify(
            [
                {"code": item.code, "name": item.name}
                for item in session.scalars(select(Currency).order_by(Currency.code))
            ]
        )


@api.get("/rates")
@authenticated
def rates_list():
    from app.batches import _ratio
    from app.exchange import ExchangeError
    from app.market import version_values

    try:
        with Session(current_app.extensions["db_engine"]) as session:
            version, values = version_values(session)
            return jsonify(
                reference_version=version.id,
                values={code: _ratio(value) for code, value in values.items()},
                rates=[
                    {
                        "source": source,
                        "destination": destination,
                        "rate": _ratio(values[source] / values[destination]),
                    }
                    for source in sorted(values)
                    for destination in sorted(values)
                    if source != destination
                ],
            )
    except ExchangeError as exc:
        abort(exc.status, str(exc))


@api.post("/demo/reference-values")
@authenticated
def demo_reference_values():
    import re
    from app.models import ReferenceValue, ReferenceVersion

    if not current_app.config["DEMO_MODE"]:
        abort(404, "Not found")
    data = request.get_json(silent=True)
    values = data.get("values") if isinstance(data, dict) else None
    if not isinstance(values, dict) or not values:
        abort(400, "A value for every currency is required")
    for code, value in values.items():
        if (
            not isinstance(code, str)
            or not isinstance(value, str)
            or not re.fullmatch(r"[0-9]{1,20}(?:\.[0-9]{1,8})?", value)
            or Decimal(value) <= 0
        ):
            abort(
                400,
                "Reference values must be positive decimals with at most eight fractional digits",
            )
    with Session(current_app.extensions["db_engine"]) as session, session.begin():
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": 0x52545641})
        codes = set(session.scalars(select(Currency.code)))
        if set(values) != codes:
            abort(400, "A value for every currency is required")
        version = ReferenceVersion(sealed=False)
        session.add(version)
        session.flush()
        for code in sorted(values):
            session.add(
                ReferenceValue(
                    version_id=version.id,
                    currency_code=code,
                    value=Decimal(values[code]),
                )
            )
        session.flush()
        version.sealed = True
        session.flush()
        version_id = version.id
    return jsonify(reference_version=version_id), 201


@api.get("/market/graph")
@authenticated
def market_graph():
    from app.exchange import ExchangeError
    from app.market import graph

    try:
        with (
            current_app.extensions["db_engine"]
            .connect()
            .execution_options(isolation_level="REPEATABLE READ") as connection
        ):
            with Session(connection) as session, session.begin():
                result = graph(session)
        return jsonify(result)
    except ExchangeError as exc:
        abort(exc.status, str(exc))


@api.get("/batches/<int:batch_id>")
@authenticated
def batch_details(batch_id):
    from fractions import Fraction
    from app.batches import _ratio
    from app.market import cycle_views, selection_view
    from app.models import Batch, BatchSelection, ReferenceValue

    with Session(current_app.extensions["db_engine"]) as session:
        batch = session.get(Batch, batch_id)
        if batch is None:
            abort(404, "Batch not found")
        selections = session.scalars(
            select(BatchSelection)
            .where(BatchSelection.batch_id == batch_id)
            .order_by(BatchSelection.id)
        ).all()
        return jsonify(
            id=batch.id,
            status=batch.status,
            reference_version=batch.reference_version_id,
            reference_values={
                value.currency_code: _ratio(Fraction(value.value))
                for value in session.scalars(
                    select(ReferenceValue).where(
                        ReferenceValue.version_id == batch.reference_version_id
                    )
                )
            },
            started_at=batch.started_at.isoformat(),
            finished_at=batch.finished_at.isoformat() if batch.finished_at else None,
            selections=[selection_view(selection) for selection in selections],
            cycles=cycle_views(session, batch_id),
        )


@api.get("/cycles/<int:cycle_id>")
@authenticated
def cycle_details(cycle_id):
    from app.market import cycle_view
    from app.models import CycleExecution, Order, OrderFill

    with Session(current_app.extensions["db_engine"]) as session:
        cycle = session.get(CycleExecution, cycle_id)
        if cycle is None:
            abort(404, "Cycle not found")
        result = cycle_view(cycle)
        fills = session.scalars(
            select(OrderFill)
            .join(Order, Order.id == OrderFill.order_id)
            .where(OrderFill.cycle_id == cycle_id, Order.user_id == g.user_id)
        ).all()
        result["own_fills"] = [
            {
                "order_id": fill.order_id,
                "source_amount": format(fill.source_amount, "f"),
                "destination_amount": format(fill.destination_amount, "f"),
            }
            for fill in fills
        ]
        return jsonify(result)


@api.get("/activity/<int:event_id>")
@authenticated
def activity_details(event_id):
    from app.models import CycleExecution, OrderFill

    with Session(current_app.extensions["db_engine"]) as session:
        event = session.scalar(
            select(ActivityEvent).where(
                ActivityEvent.id == event_id, ActivityEvent.user_id == g.user_id
            )
        )
        if event is None:
            abort(404, "Activity not found")
        entries = session.execute(
            select(LedgerEntry, Account)
            .join(Account, Account.id == LedgerEntry.account_id)
            .where(
                LedgerEntry.transaction_id == event.transaction_id,
                Account.user_id == g.user_id,
            )
        ).all()
        fill = (
            session.scalar(
                select(OrderFill)
                .join(CycleExecution, CycleExecution.id == OrderFill.cycle_id)
                .where(
                    OrderFill.order_id == event.order_id,
                    CycleExecution.transaction_id == event.transaction_id,
                )
            )
            if event.order_id
            else None
        )
        return jsonify(
            id=event.id,
            kind=event.kind,
            order_id=event.order_id,
            transaction_id=event.transaction_id,
            created_at=event.created_at.isoformat(),
            ledger=[
                {
                    "currency": account.currency_code,
                    "available_delta": format(entry.available_delta, "f"),
                    "reserved_delta": format(entry.reserved_delta, "f"),
                }
                for entry, account in entries
            ],
            cycle_id=fill.cycle_id if fill else None,
            fill={
                "source_amount": format(fill.source_amount, "f"),
                "destination_amount": format(fill.destination_amount, "f"),
            }
            if fill
            else None,
        )


def _require_demo():
    if not current_app.config["DEMO_MODE"]:
        abort(404, "Not found")


@api.post("/demo/benchmarks")
@authenticated
def workload_create():
    from app.exchange import ExchangeError
    from app.models import BenchmarkRun
    from app.tasks import celery
    from app.workloads import validate_config

    _require_demo()
    try:
        config = validate_config(
            request.get_json(silent=True), current_app.config["FAUCET_PRESETS"]
        )
    except ExchangeError as exc:
        abort(exc.status, str(exc))
    with Session(current_app.extensions["db_engine"]) as session, session.begin():
        run = BenchmarkRun(
            user_id=g.user_id, status="PENDING", configuration=config, result=None
        )
        session.add(run)
        session.flush()
        run_id = run.id
    try:
        celery.send_task("app.tasks.run_demo_workload", args=[run_id])
    except Exception:
        current_app.logger.exception("Could not enqueue demo workload %s", run_id)
        from app.workloads import _finish

        _finish(
            current_app.extensions["db_engine"],
            run_id,
            "FAILED",
            {"error": "Could not enqueue workload."},
        )
        abort(503, "Could not enqueue workload")
    return jsonify(id=run_id, status="PENDING", configuration=config), 202


@api.get("/demo/benchmarks")
@authenticated
def workload_list():
    from app.models import BenchmarkRun

    _require_demo()
    limit, before = pagination(default=20)
    with Session(current_app.extensions["db_engine"]) as session:
        query = (
            select(BenchmarkRun)
            .where(BenchmarkRun.user_id == g.user_id)
            .order_by(BenchmarkRun.id.desc())
        )
        if before is not None:
            query = query.where(BenchmarkRun.id < before)
        runs = session.scalars(query.limit(limit + 1)).all()
        return paged_response(
            runs,
            limit,
            lambda run: {
                "id": run.id,
                "status": run.status,
                "configuration": run.configuration,
                "created_at": run.created_at.isoformat(),
                "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            },
        )


@api.get("/demo/benchmarks/<int:run_id>")
@authenticated
def workload_details(run_id):
    from app.models import BenchmarkRun
    from app.workloads import render

    _require_demo()
    with Session(current_app.extensions["db_engine"]) as session:
        run = session.scalar(
            select(BenchmarkRun).where(
                BenchmarkRun.id == run_id, BenchmarkRun.user_id == g.user_id
            )
        )
        if run is None:
            abort(404, "Workload not found")
        return jsonify(render(session, run))


@api.post("/demo/benchmarks/<int:run_id>/cancel")
@authenticated
def workload_cancel(run_id):
    from datetime import datetime, timezone
    from app.models import BenchmarkRun

    _require_demo()
    with Session(current_app.extensions["db_engine"]) as session, session.begin():
        run = session.scalar(
            select(BenchmarkRun)
            .where(BenchmarkRun.id == run_id, BenchmarkRun.user_id == g.user_id)
            .with_for_update()
        )
        if run is None:
            abort(404, "Workload not found")
        if run.status == "PENDING":
            run.status = "CANCELED"
            run.finished_at = datetime.now(timezone.utc)
        elif run.status == "RUNNING":
            run.status = "CANCEL_REQUESTED"
        result = {"id": run.id, "status": run.status}
    return jsonify(result)
