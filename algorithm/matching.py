"""Standalone matching spike. All quantities are exact fractions or integer point ticks."""

from collections import defaultdict, deque
from dataclasses import dataclass
from fractions import Fraction
from functools import reduce
from math import gcd, lcm

TICKS = 100_000_000


class MatchingCancelled(Exception):
    """Raised when the caller requests cancellation of an in-progress search."""


def _check_cancel(cancel):
    if cancel is not None and cancel():
        raise MatchingCancelled()


@dataclass
class Order:
    id: str
    source: str
    destination: str
    ticks: int
    created: int


def _rational_lcm(values):
    """Smallest positive rational that is an integral multiple of each input."""
    return Fraction(
        reduce(lcm, (v.numerator for v in values)),
        reduce(gcd, (v.denominator for v in values)),
    )


def _exact_values(values):
    result = {}
    for currency, value in values.items():
        if isinstance(value, bool) or not isinstance(value, (int, Fraction)):
            raise ValueError("reference values must be exact integers or fractions")
        if value <= 0:
            raise ValueError("reference values must be positive")
        result[currency] = Fraction(value)
    return result


def _fillable_ticks(order, values):
    quantum = (values[order.source] / values[order.destination]).denominator
    return order.ticks // quantum * quantum


def capacities(orders, values, *, representable=False, cancel=None):
    values = _exact_values(values)
    result = defaultdict(Fraction)
    for order in orders:
        _check_cancel(cancel)
        if (
            order.source == order.destination
            or isinstance(order.ticks, bool)
            or not isinstance(order.ticks, int)
            or order.ticks < 0
        ):
            raise ValueError("invalid order")
        ticks = _fillable_ticks(order, values) if representable else order.ticks
        result[order.source, order.destination] += ticks * values[order.source] / TICKS
    return dict(result)


class Edge:
    def __init__(self, to, reverse, capacity):
        self.to, self.reverse, self.remaining = to, reverse, capacity
        self.original = capacity


def source_flow(pairs, start, *, cancel=None):
    """Split start into source/sink, then return maximum flow and path decomposition."""
    if any(
        isinstance(value, bool) or not isinstance(value, (int, Fraction)) or value < 0
        for value in pairs.values()
    ):
        raise ValueError("capacities must be nonnegative exact integers or fractions")
    pairs = {pair: Fraction(value) for pair, value in pairs.items()}
    source, sink = object(), object()
    graph = defaultdict(list)
    tracked = []

    def add(u, v, capacity, pair):
        forward = Edge(v, len(graph[v]), capacity)
        backward = Edge(u, len(graph[u]), Fraction(0))
        graph[u].append(forward)
        graph[v].append(backward)
        tracked.append((u, forward, pair))

    for (a, b), capacity in sorted(pairs.items()):
        _check_cancel(cancel)
        if capacity > 0 and a != b:
            add(
                source if a == start else a, sink if b == start else b, capacity, (a, b)
            )

    total = Fraction(0)
    while True:
        levels = {source: 0}
        queue = deque([source])
        while queue:
            _check_cancel(cancel)
            u = queue.popleft()
            for edge in graph[u]:
                if edge.remaining > 0 and edge.to not in levels:
                    levels[edge.to] = levels[u] + 1
                    queue.append(edge.to)
        if sink not in levels:
            break
        index = defaultdict(int)

        def send(limit):
            nodes, path, limits = [source], [], [limit]
            while nodes:
                _check_cancel(cancel)
                u = nodes[-1]
                if u is sink:
                    pushed = limits[-1]
                    for origin, edge in path:
                        edge.remaining -= pushed
                        graph[edge.to][edge.reverse].remaining += pushed
                    return pushed
                while index[u] < len(graph[u]):
                    edge = graph[u][index[u]]
                    if edge.remaining > 0 and levels.get(edge.to) == levels[u] + 1:
                        path.append((u, edge))
                        nodes.append(edge.to)
                        limits.append(min(limits[-1], edge.remaining))
                        break
                    index[u] += 1
                else:
                    nodes.pop()
                    limits.pop()
                    if path:
                        parent, _ = path.pop()
                        index[parent] += 1
            return Fraction(0)

        while True:
            pushed = send(sum((e.remaining for e in graph[source]), Fraction(0)))
            if not pushed:
                break
            total += pushed

    # Positive flow may also contain circulation; extract source-to-sink paths only.
    positive = defaultdict(list)
    for u, edge, pair in tracked:
        amount = edge.original - edge.remaining
        if amount > 0:
            positive[u].append([edge.to, amount, pair])
    paths = []
    remaining = total
    while remaining:

        def find():
            nodes, seen, path = [source], {source}, []
            choices = [iter(positive[source])]
            while nodes:
                _check_cancel(cancel)
                if nodes[-1] is sink:
                    return path
                item = next(choices[-1], None)
                if item is None:
                    seen.remove(nodes.pop())
                    choices.pop()
                    if path:
                        path.pop()
                    continue
                v, amount, _ = item
                if amount > 0 and v not in seen:
                    seen.add(v)
                    nodes.append(v)
                    path.append(item)
                    choices.append(iter(positive[v]))
            return None

        path = find()
        if path is None:
            raise AssertionError("flow decomposition failed")
        amount = min(item[1] for item in path)
        for item in path:
            item[1] -= amount
        paths.append((tuple(item[2] for item in path), amount))
        remaining -= amount
    return total, paths


def select(pairs, *, cancel=None):
    currencies = sorted({c for pair in pairs for c in pair})
    best = None
    for currency in currencies:
        _check_cancel(cancel)
        flow, paths = source_flow(pairs, currency, cancel=cancel)
        if best is None or flow > best[1]:
            best = currency, flow, paths
    return best


def settle_selected(orders, values, *, cancel=None):
    """Return selected flow and exactly representable fills, without mutating inputs.

    Process one selection only. Callers must address precision-blocked paths before
    attempting another selection; blindly rebuilding can select the same zero fill.
    """
    values = _exact_values(values)
    # Each individual fill must pay an integral destination tick. Capacities
    # below that order's pair quantum remain reserved for a later rate snapshot.
    remaining = {order.id: _fillable_ticks(order, values) for order in orders}
    if len(remaining) != len(orders):
        raise ValueError("duplicate order id")
    pairs = capacities(orders, values, representable=True, cancel=cancel)
    chosen = select(pairs, cancel=cancel)
    if chosen is None:
        return None, []
    fills = []
    for path, allocated in chosen[2]:
        _check_cancel(cancel)
        quantum = _rational_lcm([values[a] / TICKS for a, _ in path])
        actual = (allocated // quantum) * quantum
        if not actual:
            continue
        legs = []
        for a, b in path:
            ticks = actual * TICKS / values[a]
            assert ticks.denominator == 1
            needed = ticks.numerator
            for order in sorted(orders, key=lambda o: (o.created, o.id)):
                _check_cancel(cancel)
                if (order.source, order.destination) == (a, b) and needed:
                    take = min(needed, remaining[order.id])
                    if take:
                        remaining[order.id] -= take
                        needed -= take
                        legs.append((order.id, take))
            if needed:
                raise AssertionError("selected flow exceeds remaining order capacity")
        fills.append((path, actual, legs))
    return chosen, fills


def _simple_cycles(pairs, *, cancel=None):
    """Enumerate each directed simple cycle once, in stable code order."""
    nodes = sorted({c for pair, amount in pairs.items() if amount > 0 for c in pair})
    adjacency = {
        n: sorted(
            b for (a, b), amount in pairs.items() if a == n and amount > 0 and a != b
        )
        for n in nodes
    }
    for start in nodes:
        _check_cancel(cancel)
        path, seen = [start], {start}
        choices = [iter(adjacency[start])]
        while path:
            _check_cancel(cancel)
            nxt = next(choices[-1], None)
            if nxt is None:
                seen.remove(path.pop())
                choices.pop()
            elif nxt == start and len(path) > 1:
                yield tuple(zip(path, path[1:] + [start]))
            elif nxt > start and nxt not in seen:
                path.append(nxt)
                seen.add(nxt)
                choices.append(iter(adjacency[nxt]))


def fallback_cycle(orders, values, *, cancel=None, direct_only=False):
    """Return one exactly representable simple cycle when flow paths are blocked."""
    values = _exact_values(values)
    pairs = capacities(orders, values, representable=True, cancel=cancel)
    if direct_only:
        paths = (
            ((a, b), (b, a))
            for a, b in sorted(pairs)
            if a < b and pairs[a, b] > 0 and pairs.get((b, a), 0) > 0
        )
    else:
        paths = _simple_cycles(pairs, cancel=cancel)
    for path in paths:
        _check_cancel(cancel)
        quantum = _rational_lcm([values[a] / TICKS for a, _ in path])
        amount = (min(pairs[pair] for pair in path) // quantum) * quantum
        if not amount:
            continue
        legs = []
        for a, b in path:
            needed = int(amount * TICKS / values[a])
            for order in sorted(orders, key=lambda o: (o.created, o.id)):
                _check_cancel(cancel)
                if (order.source, order.destination) == (a, b) and needed:
                    take = min(needed, _fillable_ticks(order, values))
                    if take:
                        legs.append((order.id, take))
                        needed -= take
            assert needed == 0
        return path, amount, legs
    return None


def settle_batch(orders, values, *, cancel=None):
    """Run selections to exhaustion; use exact simple-cycle search if blocked.

    Returns (selection records, settled cycles, remaining ticks by order id).
    This spike is intentionally in-memory and does not provide transactional locks.
    """
    values = _exact_values(values)
    current = [Order(o.id, o.source, o.destination, o.ticks, o.created) for o in orders]
    records, settled = [], []
    while True:
        _check_cancel(cancel)
        chosen, fills = settle_selected(current, values, cancel=cancel)
        if chosen is None or chosen[1] == 0:
            break
        records.append((chosen[0], chosen[1]))
        if not fills:
            # The flow decomposition can be incompatible with the point lattice.
            # Search all simple cycles, rather than dropping live order capacity.
            fallback = fallback_cycle(current, values, cancel=cancel)
            if fallback:
                fills = [fallback]
            if not fills:
                break
        by_id = {o.id: o for o in current}
        for path, amount, legs in fills:
            for order_id, ticks in legs:
                by_id[order_id].ticks -= ticks
                assert by_id[order_id].ticks >= 0
            settled.append((path, amount, legs))
    return records, settled, {o.id: o.ticks for o in current}
