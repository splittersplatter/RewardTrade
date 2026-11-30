"""Read-only aggregated market graph and privacy-safe batch traces."""

from collections import defaultdict
from fractions import Fraction

from sqlalchemy import func, select

from algorithm.matching import Order as FlowOrder, capacities
from app.batches import _ratio, _ticks
from app.exchange import latest_version
from app.models import (
    Batch,
    BatchSelection,
    Currency,
    CycleExecution,
    Order,
    ReferenceValue,
    Reservation,
)
from app.orders import OPEN


def version_values(session):
    version = latest_version(session)
    values = {
        value.currency_code: Fraction(value.value)
        for value in session.scalars(
            select(ReferenceValue).where(ReferenceValue.version_id == version.id)
        )
    }
    return version, values


def graph(session):
    version, values = version_values(session)
    currencies = session.scalars(select(Currency).order_by(Currency.code)).all()
    rows = session.execute(
        select(Order, Reservation)
        .join(Reservation, Reservation.order_id == Order.id)
        .where(
            Order.status.in_(OPEN), Order.remaining > 0, Order.expires_at > func.now()
        )
        .order_by(Order.created_at, Order.id)
    ).all()
    orders = [
        FlowOrder(
            str(order.id),
            order.source_currency,
            order.destination_currency,
            _ticks(min(order.remaining, reservation.remaining)),
            i,
        )
        for i, (order, reservation) in enumerate(rows)
        if min(order.remaining, reservation.remaining) > 0
    ]
    raw, eligible = (
        capacities(orders, values),
        capacities(orders, values, representable=True),
    )
    incoming, outgoing = defaultdict(Fraction), defaultdict(Fraction)
    edges = []
    for (source, destination), amount in sorted(raw.items()):
        if amount <= 0:
            continue
        outgoing[source] += amount
        incoming[destination] += amount
        edges.append(
            {
                "source": source,
                "destination": destination,
                "raw_capacity": _ratio(amount),
                "representable_capacity": _ratio(eligible[source, destination]),
                "rate": _ratio(values[source] / values[destination]),
            }
        )
    latest = session.scalar(select(Batch).order_by(Batch.id.desc()).limit(1))
    current = session.scalar(
        select(Batch)
        .where(Batch.status == "RUNNING")
        .order_by(Batch.id.desc())
        .limit(1)
    )
    selected_batch = current or latest
    trace = (
        session.scalar(
            select(BatchSelection)
            .where(BatchSelection.batch_id == selected_batch.id)
            .order_by(BatchSelection.id.desc())
            .limit(1)
        )
        if selected_batch
        else None
    )
    nodes = [
        {
            "code": currency.code,
            "name": currency.name,
            "reference_value": _ratio(values[currency.code]),
            "inflow": _ratio(incoming[currency.code]),
            "outflow": _ratio(outgoing[currency.code]),
        }
        for currency in currencies
        if currency.code in values
    ]
    return {
        "reference_version": version.id,
        "nodes": nodes,
        "edges": edges,
        "queue_depth": len(orders),
        "active_batch": current.id if current else None,
        "displayed_batch": selected_batch.id if selected_batch else None,
        "displayed_batch_reference_version": selected_batch.reference_version_id
        if selected_batch
        else None,
        "displayed_batch_reference_values": {
            value.currency_code: _ratio(Fraction(value.value))
            for value in session.scalars(
                select(ReferenceValue).where(
                    ReferenceValue.version_id == selected_batch.reference_version_id
                )
            )
        }
        if selected_batch
        else {},
        "selection": selection_view(trace) if trace else None,
        "cycles": cycle_views(session, selected_batch.id) if selected_batch else [],
    }


def selection_view(trace):
    return {
        "id": trace.id,
        "batch_id": trace.batch_id,
        "source": trace.source,
        "source_flow": {
            "numerator": trace.source_flow_numerator,
            "denominator": trace.source_flow_denominator,
        },
        "graph": trace.graph,
        "decomposition": trace.decomposition,
        "planned_cycles": trace.planned_cycles,
        "status": trace.status,
        "created_at": trace.created_at.isoformat(),
    }


def cycle_view(cycle):
    return {
        "id": cycle.id,
        "batch_id": cycle.batch_id,
        "selection_id": cycle.selection_id,
        "path": cycle.path,
        "cycle_flow": {
            "numerator": cycle.flow_numerator,
            "denominator": cycle.flow_denominator,
        },
        "edge_count": cycle.edge_count,
        "status": cycle.status,
    }


def cycle_views(session, batch_id):
    return [
        cycle_view(cycle)
        for cycle in session.scalars(
            select(CycleExecution)
            .where(CycleExecution.batch_id == batch_id)
            .order_by(CycleExecution.id)
        )
    ]
