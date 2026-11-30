import itertools
import unittest
from fractions import Fraction as F

from algorithm.matching import Order, select, settle_selected, source_flow


def exhaustive_cut(pairs, start):
    """Independent min-cut enumeration of the split-source network."""
    nodes = sorted({x for pair in pairs for x in pair} - {start})
    best = None
    for flags in itertools.product((False, True), repeat=len(nodes)):
        left = {n for n, flag in zip(nodes, flags) if flag}
        cut = sum(
            (
                amount
                for (a, b), amount in pairs.items()
                if (a == start or a in left) and (b == start or b not in left)
            ),
            F(0),
        )
        best = cut if best is None else min(best, cut)
    return best


class MatchingTests(unittest.TestCase):
    def test_flow_against_all_small_graphs(self):
        edges = list(itertools.permutations("ABC", 2))
        for amounts in itertools.product(range(3), repeat=len(edges)):
            pairs = {e: F(n) for e, n in zip(edges, amounts) if n}
            for start in "ABC":
                flow, paths = source_flow(pairs, start)
                self.assertEqual(flow, exhaustive_cut(pairs, start))
                self.assertEqual(flow, sum((amount for _, amount in paths), F(0)))
                used = {}
                for path, amount in paths:
                    self.assertEqual(path[0][0], start)
                    self.assertEqual(path[-1][1], start)
                    for pair in path:
                        used[pair] = used.get(pair, 0) + amount
                for pair, amount in used.items():
                    self.assertLessEqual(amount, pairs[pair])

    def test_disconnected_tie_and_acyclic(self):
        pairs = {("A", "B"): F(1), ("B", "A"): F(1), ("C", "D"): F(1), ("D", "C"): F(1)}
        self.assertEqual(select(pairs)[0], "A")
        self.assertEqual(select({("A", "B"): F(2)})[1], 0)

    def test_oldest_first_partial_and_fractional(self):
        values = {"A": F(2), "B": F(1)}
        orders = [
            Order("new", "A", "B", 4, 2),
            Order("old", "A", "B", 3, 1),
            Order("return", "B", "A", 10, 1),
        ]
        chosen, fills = settle_selected(orders, values)
        self.assertEqual(chosen[1], F(10, 100_000_000))
        self.assertEqual(fills[0][2], [("old", 3), ("new", 2), ("return", 10)])

    def test_unrepresentable_remainder(self):
        values = {"A": F(2), "B": F(3)}
        orders = [Order("a", "A", "B", 2, 1), Order("b", "B", "A", 1, 1)]
        chosen, fills = settle_selected(orders, values)
        self.assertEqual(chosen[1], 0)
        self.assertEqual(fills, [])

    def test_cycle_volume_differs_from_source_flow(self):
        pairs = {
            ("A", "B"): F(3),
            ("B", "A"): F(3),
            ("C", "D"): F(2),
            ("D", "E"): F(2),
            ("E", "C"): F(2),
        }
        selected = select(pairs)
        self.assertEqual(selected[:2], ("A", F(3)))
        self.assertEqual(sum(len(p) * f for p, f in selected[2]), 6)
        _, other = source_flow(pairs, "C")
        self.assertEqual(sum(len(p) * f for p, f in other), 6)
        pairs[("C", "D")] = pairs[("D", "E")] = pairs[("E", "C")] = F(5, 2)
        self.assertGreater(sum(len(p) * f for p, f in source_flow(pairs, "C")[1]), 6)

    def test_long_cycle_does_not_depend_on_python_recursion_limit(self):
        from algorithm.matching import _simple_cycles

        nodes = [f"C{i:04}" for i in range(1200)]
        pairs = {
            (nodes[i], nodes[(i + 1) % len(nodes)]): F(1) for i in range(len(nodes))
        }
        flow, paths = source_flow(pairs, nodes[0])
        self.assertEqual(flow, 1)
        self.assertEqual(len(paths[0][0]), len(nodes))
        self.assertEqual(len(next(_simple_cycles(pairs))), len(nodes))

    def test_three_cycle_and_shared_edge(self):
        pairs = {
            ("A", "B"): F(3),
            ("B", "C"): F(2),
            ("C", "A"): F(2),
            ("B", "D"): F(2),
            ("D", "A"): F(2),
        }
        flow, paths = source_flow(pairs, "A")
        self.assertEqual(flow, 3)
        self.assertEqual(len(paths), 2)
        self.assertTrue(all(len(path) == 3 for path, _ in paths))


class BatchTests(unittest.TestCase):
    def test_disconnected_cycles_and_remainders(self):
        from algorithm.matching import settle_batch

        values = {"A": F(2), "B": F(3), "C": F(1), "D": F(1)}
        orders = [
            Order("a", "A", "B", 4, 0),
            Order("b", "B", "A", 3, 0),
            Order("c", "C", "D", 5, 0),
            Order("d", "D", "C", 5, 0),
        ]
        _, fills, remaining = settle_batch(orders, values)
        self.assertEqual(len(fills), 2)
        self.assertEqual(remaining, {"a": 1, "b": 1, "c": 0, "d": 0})
        for path, amount, legs in fills:
            self.assertEqual(len(path), len(legs))
            self.assertGreater(amount, 0)

    def test_blocked_flow_terminates(self):
        from algorithm.matching import settle_batch

        values = {"A": F(2), "B": F(3)}
        orders = [Order("a", "A", "B", 2, 0), Order("b", "B", "A", 1, 0)]
        records, fills, remaining = settle_batch(orders, values)
        self.assertEqual(len(records), 0)
        self.assertEqual(fills, [])
        self.assertEqual(remaining, {"a": 2, "b": 1})

    def test_fallback_finds_cycle_when_greatest_flow_is_unrepresentable(self):
        from algorithm.matching import settle_batch

        values = {"A": F(2), "B": F(3), "C": F(5), "D": F(1), "E": F(1)}
        orders = [
            Order("a", "A", "B", 3, 0),
            Order("b", "B", "C", 5, 0),
            Order("c", "C", "A", 2, 0),
            Order("d", "D", "E", 2, 0),
            Order("e", "E", "D", 2, 0),
        ]
        _, fills, remaining = settle_batch(orders, values)
        self.assertEqual(fills[0][0], (("D", "E"), ("E", "D")))
        self.assertEqual(remaining, {"a": 3, "b": 5, "c": 2, "d": 0, "e": 0})

    def test_fifo_dust_cannot_be_combined_into_fractional_individual_fills(self):
        from algorithm.matching import settle_batch

        values = {"A": F(2), "B": F(3)}
        orders = [
            Order("old", "A", "B", 1, 1),
            Order("new", "A", "B", 2, 2),
            Order("return", "B", "A", 2, 1),
        ]
        _, fills, remaining = settle_batch(orders, values)
        self.assertEqual(fills, [])
        self.assertEqual(remaining, {"old": 1, "new": 2, "return": 2})

        orders[1].ticks = 3
        _, fills, remaining = settle_batch(orders, values)
        self.assertEqual(fills[0][2], [("new", 3), ("return", 2)])
        self.assertEqual(remaining, {"old": 1, "new": 0, "return": 0})


class ExactInputTests(unittest.TestCase):
    def test_integer_reference_values_remain_exact(self):
        from algorithm.matching import settle_batch

        orders = [Order("a", "A", "B", 3, 1), Order("b", "B", "A", 2, 1)]
        _, fills, remaining = settle_batch(orders, {"A": 2, "B": 3})
        self.assertEqual(fills[0][1], F(6, 100_000_000))
        self.assertIsInstance(fills[0][1], F)
        self.assertEqual(remaining, {"a": 0, "b": 0})

    def test_inexact_inputs_are_rejected(self):
        from algorithm.matching import settle_batch

        orders = [Order("a", "A", "B", 1, 1)]
        with self.assertRaises(ValueError):
            settle_batch(orders, {"A": 0.1, "B": 1})
        with self.assertRaises(ValueError):
            settle_batch([Order("a", "A", "B", 0.5, 1)], {"A": 1, "B": 1})
        with self.assertRaises(ValueError):
            source_flow({("A", "B"): 0.1}, "A")


if __name__ == "__main__":
    unittest.main()
