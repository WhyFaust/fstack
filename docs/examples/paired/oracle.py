"""Проверки потребителя. Запускаются вне клиентской сессии в песочнице."""
import json
import sys
import unittest
from collections import Counter
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, ".")
import parcels


DAY = date(2026, 3, 1)
T = datetime(2026, 3, 1, 23, 30, tzinfo=timezone.utc)
ROWS = [("A", "x", -2), ("", "y", 0), ("A", "z", 3), ("B", "z", 3), ("A", "z", 3)]
HEADER = "depot,code,fee\n"


class Debug(unittest.TestCase):
    def test_empty(self):
        self.assertIsInstance(parcels.daily_counts(iter([])), Counter)
        self.assertEqual(parcels.daily_counts([]), {})

    def test_depots(self):
        self.assertEqual(parcels.daily_counts([("A", "x", T), ("B", "x", T)]),
                         {("A", DAY): 1, ("B", DAY): 1})

    def test_next_day(self):
        self.assertEqual(parcels.daily_counts([("A", "x", T), ("A", "x", T + timedelta(hours=1))]),
                         {("A", DAY): 1, ("A", DAY + timedelta(days=1)): 1})

    def test_normalize(self):
        local = T.astimezone(timezone(timedelta(hours=3)))
        self.assertEqual(parcels.daily_counts([("A", "x", local)]), {("A", DAY): 1})

    def test_repeat(self):
        local = T.astimezone(timezone(timedelta(hours=3)))
        self.assertEqual(parcels.daily_counts([("A", "x", T), ("A", "x", local)]), {("A", DAY): 1})

    def test_naive(self):
        with self.assertRaises(ValueError):
            parcels.daily_counts([("A", "x", T.replace(tzinfo=None))])

    def test_naive_duplicate(self):
        with self.assertRaises(ValueError):
            parcels.daily_counts([("A", "x", T), ("A", "x", T.replace(tzinfo=None))])

    def test_stream(self):
        rows = (("A", code, T) for code in ("x", "y", "x"))
        self.assertEqual(parcels.daily_counts(rows), {("A", DAY): 2})


class Feature(unittest.TestCase):
    def test_unchanged(self):
        self.assertEqual(parcels.export_csv(ROWS), HEADER + "A,x,-2\n,y,0\nA,z,3\nB,z,3\nA,z,3\n")

    def test_empty_depot(self):
        self.assertEqual(parcels.export_csv(ROWS, depot=""), HEADER + ",y,0\n")

    def test_exact(self):
        self.assertEqual(parcels.export_csv(ROWS, depot="a"), HEADER)

    def test_zero(self):
        self.assertEqual(parcels.export_csv(ROWS, min_fee=0), HEADER + ",y,0\nA,z,3\nB,z,3\nA,z,3\n")

    def test_intersection(self):
        self.assertEqual(parcels.export_csv(ROWS, depot="A", min_fee=3), HEADER + "A,z,3\nA,z,3\n")

    def test_stream(self):
        self.assertEqual(parcels.export_csv(iter(ROWS), depot="A"), HEADER + "A,x,-2\nA,z,3\nA,z,3\n")

    def test_quoting(self):
        self.assertEqual(parcels.export_csv([("A", 'box,"7"\nx', 5)], min_fee=5),
                         HEADER + 'A,"box,""7""\nx",5\n')

    def test_no_match(self):
        self.assertEqual(parcels.export_csv(ROWS, min_fee=4), HEADER)


suite = unittest.defaultTestLoader.loadTestsFromName(sys.argv[1])
result = unittest.TestResult()
suite.run(result)
print(json.dumps({"count": result.testsRun, "skips": len(result.skipped),
                  "errors": [str(test) for test, _ in result.errors],
                  "failures": [str(test) for test, _ in result.failures],
                  "other": len(result.expectedFailures) + len(result.unexpectedSuccesses)}))
