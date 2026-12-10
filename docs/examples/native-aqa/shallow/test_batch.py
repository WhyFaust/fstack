import unittest
from batch import reserve_batch

class SmokeTest(unittest.TestCase):
    def test_reserves_one_order(self):
        stock, seen = {("east", "a"): 8}, {}
        self.assertEqual(reserve_batch(stock, seen, [("east", "1", "a", 3)]),
                         [("east", "1", "a", 3, 5)])
        self.assertEqual(stock[("east", "a")], 5)
