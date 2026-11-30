from fractions import Fraction

import pytest

from algorithm.matching import MatchingCancelled, Order, settle_batch
from app.benchmarks import compare, generate_workload, simple_match, verify_allocations


def test_three_cycle_resolves_without_direct_pairs():
    values = {"A": Fraction(1), "B": Fraction(1), "C": Fraction(1)}
    orders = [
        Order("1", "A", "B", 100_000_000, 0),
        Order("2", "B", "C", 100_000_000, 1),
        Order("3", "C", "A", 100_000_000, 2),
    ]
    records, flow_cycles, flow_remaining = settle_batch(orders, values)
    simple_cycles, simple_remaining = simple_match(orders, values)
    pair_cycles, pair_remaining = simple_match(orders, values, direct_only=True)
    assert records and len(flow_cycles) == len(simple_cycles) == 1
    assert pair_cycles == [] and all(pair_remaining.values())
    assert verify_allocations(orders, values, flow_cycles, flow_remaining)
    assert verify_allocations(orders, values, simple_cycles, simple_remaining)
    assert verify_allocations(orders, values, pair_cycles, pair_remaining)
    assert all(order.ticks == 100_000_000 for order in orders)


def test_seeded_workloads_and_algorithm_copies_are_reproducible():
    config = {"seed": 42, "currencies": 4, "orders": 20, "max_points": 10}
    first = generate_workload(config)
    second = generate_workload(config)
    assert first == second
    result = compare(config)
    assert len(result["results"]) == 3
    assert all(
        item["correct"] and item["input_fingerprint"] == first[2]
        for item in result["results"]
    )
    assert result["results"][0]["source_flow_total"] is not None
    assert all(item["source_flow_total"] is None for item in result["results"][1:])
    assert generate_workload({**config, "seed": 43})[2] != first[2]


def test_cancellation_interrupts_flow_and_cycle_search():
    config = {"seed": 8, "currencies": 10, "orders": 100, "max_points": 3}
    orders, values, _ = generate_workload(config)
    calls = 0

    def cancel():
        nonlocal calls
        calls += 1
        return calls > 20

    with pytest.raises(MatchingCancelled):
        settle_batch(orders, values, cancel=cancel)
    calls = 0
    with pytest.raises(MatchingCancelled):
        simple_match(orders, values, cancel=cancel)
