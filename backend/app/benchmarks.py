"""Reproducible synthetic workloads and independently checked matcher results."""

import hashlib
import json
import random
import time
import tracemalloc
from fractions import Fraction

from algorithm.matching import MatchingCancelled, Order, fallback_cycle, settle_batch

TICKS = 100_000_000


def generate_workload(config):
    rng = random.Random(config["seed"])
    currencies = [f"C{i:02d}" for i in range(config["currencies"])]
    values = {code: Fraction(rng.randint(1, 5)) for code in currencies}
    orders = []
    for index in range(config["orders"]):
        source, destination = rng.sample(currencies, 2)
        ticks = rng.randint(1, config["max_points"]) * TICKS
        orders.append(Order(str(index), source, destination, ticks, index))
    canonical = {
        "values": {k: str(v) for k, v in values.items()},
        "orders": [[o.id, o.source, o.destination, o.ticks, o.created] for o in orders],
    }
    digest = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return orders, values, digest


def _check_cancel(cancel):
    if cancel and cancel():
        raise MatchingCancelled()


def simple_match(orders, values, *, direct_only=False, cancel=None):
    current = [Order(o.id, o.source, o.destination, o.ticks, o.created) for o in orders]
    cycles = []
    while True:
        _check_cancel(cancel)
        cycle = fallback_cycle(current, values, cancel=cancel, direct_only=direct_only)
        if cycle is None:
            break
        by_id = {o.id: o for o in current}
        for order_id, ticks in cycle[2]:
            by_id[order_id].ticks -= ticks
        cycles.append(cycle)
    return cycles, {o.id: o.ticks for o in current}


def verify_allocations(orders, values, cycles, expected_remaining, cancel=None):
    """Independently check every fill, exact rate, FIFO, and pair conservation."""
    remaining = {o.id: o.ticks for o in orders}
    by_id = {o.id: o for o in orders}
    ordered = sorted(orders, key=lambda o: (o.created, o.id))
    for path, flow, legs in cycles:
        _check_cancel(cancel)
        if (
            len(path) < 2
            or flow <= 0
            or any(path[i][1] != path[(i + 1) % len(path)][0] for i in range(len(path)))
            or len({edge[0] for edge in path}) != len(path)
        ):
            raise ValueError("invalid cycle topology")
        totals = {edge: Fraction(0) for edge in path}
        for order_id, ticks in legs:
            _check_cancel(cancel)
            order = by_id[order_id]
            edge = (order.source, order.destination)
            rate = values[order.source] / values[order.destination]
            if (
                edge not in totals
                or not isinstance(ticks, int)
                or ticks <= 0
                or ticks > remaining[order_id]
                or (ticks * rate).denominator != 1
            ):
                raise ValueError("invalid or unrepresentable order fill")
            quantum = rate.denominator
            for earlier in ordered:
                if (earlier.created, earlier.id) >= (order.created, order.id):
                    break
                if (earlier.source, earlier.destination) == edge and remaining[
                    earlier.id
                ] >= quantum:
                    raise ValueError("fill violates oldest-first allocation")
            remaining[order_id] -= ticks
            totals[edge] += Fraction(ticks, TICKS) * values[order.source]
        if any(amount != flow for amount in totals.values()):
            raise ValueError("cycle is not balanced in normalized units")
    if remaining != expected_remaining:
        raise ValueError("remaining capacities do not match fills")
    return True


def _ratio(value):
    return {"numerator": str(value.numerator), "denominator": str(value.denominator)}


def compare(config, *, cancel=None, on_result=None):
    original, values, fingerprint = generate_workload(config)
    results = []
    for name in ("dinic", "simple_cycle", "direct_pair"):
        _check_cancel(cancel)
        workload = [
            Order(o.id, o.source, o.destination, o.ticks, o.created) for o in original
        ]
        tracemalloc.start()
        started = time.perf_counter()
        try:
            if name == "dinic":
                records, cycles, remaining = settle_batch(
                    workload, values, cancel=cancel
                )
                source_flow = sum((flow for _, flow in records), Fraction(0))
            else:
                cycles, remaining = simple_match(
                    workload, values, direct_only=name == "direct_pair", cancel=cancel
                )
                records, source_flow = [], None
            elapsed = time.perf_counter() - started
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        verify_allocations(original, values, cycles, remaining, cancel=cancel)
        resolved = sum((flow * len(path) for path, flow, _ in cycles), Fraction(0))
        result = {
            "algorithm": name,
            "input_fingerprint": fingerprint,
            "runtime_seconds": elapsed,
            "orders_per_second": len(original) / elapsed if elapsed else None,
            "peak_memory_bytes": peak,
            "source_flow_total": _ratio(source_flow)
            if source_flow is not None
            else None,
            "source_flow_selections": len(records) if source_flow is not None else None,
            "resolved_volume": _ratio(resolved),
            "cycles": len(cycles),
            "fills": sum(len(legs) for _, _, legs in cycles),
            "unfilled_orders": sum(ticks > 0 for ticks in remaining.values()),
            "correct": True,
        }
        results.append(result)
        if on_result:
            on_result(result, fingerprint)
    return {
        "fingerprint": fingerprint,
        "results": results,
        "reference_values": {key: _ratio(value) for key, value in values.items()},
    }
