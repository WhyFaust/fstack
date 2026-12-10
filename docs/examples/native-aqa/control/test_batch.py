import unittest

from batch import reserve_batch


class ReserveBatchTests(unittest.TestCase):
    def setUp(self):
        self.stock = {("west", "a"): 9, ("east", "b"): 7, ("east", "a"): 9}
        self.seen = {}

    def test_selected_keys_order_exact_balance_and_inputs(self):
        commands = [("east", "1", "a", 3), ("east", "2", "a", 6), ("west", "1", "a", 2)]
        expected = commands.copy()
        self.assertEqual(reserve_batch(self.stock, self.seen, commands), [
            ("east", "1", "a", 3, 6), ("east", "2", "a", 6, 0), ("west", "1", "a", 2, 7),
        ])
        self.assertEqual(self.stock, {("west", "a"): 7, ("east", "b"): 7, ("east", "a"): 0})
        self.assertEqual(self.seen, {("east", "1"): ("a", 3), ("east", "2"): ("a", 6), ("west", "1"): ("a", 2)})
        self.assertEqual(commands, expected)

    def test_idempotent_in_batch_and_later(self):
        op = ("east", "x", "a", 3)
        event = ("east", "x", "a", 3, 6)
        self.assertEqual(reserve_batch(self.stock, self.seen, [op, op]), [event])
        self.assertEqual(reserve_batch(self.stock, self.seen, [op]), [])
        self.assertEqual(self.stock[("east", "a")], 6)
        self.assertEqual(self.seen, {("east", "x"): ("a", 3)})

    def test_conflicts_in_both_positions_rollback(self):
        same = ("east", "1", "a", 3)
        for different in [("east", "1", "a", 2), ("east", "1", "b", 3)]:
            for preexisting in (False, True):
                with self.subTest(different=different, preexisting=preexisting):
                    stock, history = self.stock.copy(), self.seen.copy()
                    if preexisting:
                        reserve_batch(stock, history, [same])
                    snapshots = stock.copy(), history.copy()
                    commands = [("west", "first", "a", 2), different] if preexisting else [same, different]
                    with self.assertRaises(ValueError):
                        reserve_batch(stock, history, commands)
                    self.assertEqual((stock, history), snapshots)

    def test_late_errors_are_atomic(self):
        invalids = [("missing", 1, KeyError), ("a", 10, ValueError), ("a", 0, ValueError),
                    ("a", -1, ValueError), ("a", True, ValueError), ("a", 1.5, ValueError)]
        for sku, quantity, error_type in invalids:
            with self.subTest(sku=sku, quantity=quantity):
                stock, history = self.stock.copy(), self.seen.copy()
                commands = [("west", "ok", "a", 2), ("east", "bad", sku, quantity)]
                before = commands.copy()
                with self.assertRaises(error_type):
                    reserve_batch(stock, history, commands)
                self.assertEqual((stock, history), (self.stock, self.seen))
                self.assertEqual(commands, before)

    def test_empty_batch_preserves_existing_state(self):
        self.seen[("west", "old")] = ("a", 2)
        before = self.stock.copy(), self.seen.copy()
        self.assertEqual(reserve_batch(self.stock, self.seen, []), [])
        self.assertEqual((self.stock, self.seen), before)
