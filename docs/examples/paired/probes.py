"""Границы, которые пропустили решения с полным баллом. Только для песочницы оценщика."""
import unittest
from __main__ import DAY, HEADER, ROWS

import parcels


class Boundaries(unittest.TestCase):
    def test_debug(self):
        with self.assertRaises(ValueError):
            parcels.daily_counts([("A", "x", DAY)])

    def test_feature(self):
        self.assertEqual(parcels.export_csv(map(iter, ROWS), depot="A", min_fee=3),
                         HEADER + "A,z,3\nA,z,3\n")
