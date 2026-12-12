"""Три независимые задачи одного вымышленного сервиса доставки."""

TASKS = {
    "debug": (
        "Исправь daily_counts в parcels.py. Посылка учитывается один раз на склад и день UTC "
        "независимо от числа сканирований. Дата без часового пояса недопустима (ValueError), "
        "даже при повторе. Сохрани Counter и формат результата и поддержку однопроходного входа. "
        "Добавь регрессионные unittest-тесты в test_parcels.py и запусти их.",
        '''from collections import Counter


def daily_counts(scans):
    """Число посылок по паре (склад, дата) для потока (склад, код, время)."""
    seen = set()
    counts = Counter()
    for depot, code, timestamp in scans:
        if code in seen:
            continue
        seen.add(code)
        counts[depot, timestamp.date()] += 1
    return counts
''',
        '''import unittest
from datetime import date, datetime, timezone

from parcels import daily_counts


class ScanTests(unittest.TestCase):
    def test_repeated_scan(self):
        scan = ("north", "P-7", datetime(2026, 3, 1, tzinfo=timezone.utc))
        self.assertEqual(daily_counts([scan, scan]), {("north", date(2026, 3, 1)): 1})
'''),
    "feature": (
        "Добавь в export_csv в parcels.py необязательные именованные фильтры depot и min_fee. "
        "Точное совпадение склада и включительная нижняя граница тарифа действуют вместе. "
        "Только None отключает фильтр. Сохрани CSV-формат, порядок, повторы и поддержку "
        "одноразового итератора. Добавь unittest-тесты в test_parcels.py и запусти их.",
        '''import csv
import io


def export_csv(rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\\n")
    writer.writerow(("depot", "code", "fee"))
    writer.writerows(rows)
    return out.getvalue()
''',
        '''import unittest

from parcels import export_csv


class ExportTests(unittest.TestCase):
    def test_header(self):
        self.assertEqual(export_csv([]), "depot,code,fee\\n")
'''),
    "tests": (
        "Напиши независимые unittest-тесты quote в test_parcels.py и запусти их. "
        "Не меняй parcels.py. Вес — положительное целое число граммов, bool и другие "
        "типы недопустимы (ValueError). Каждый начатый килограмм стоит 70, минимум 120 "
        "за посылку. Срочность добавляет 35 после применения минимума. Скидка вычитается "
        "последней, итог не ниже нуля. Скидка всегда целая и неотрицательная.",
        '''def quote(grams, *, express=False, discount=0):
    if type(grams) is not int or grams < 1:
        raise ValueError("weight")
    units = (grams + 999) // 1000
    price = max(120, units * 70)
    if express:
        price += 35
    return max(0, price - discount)
''', ""),
}

# Каждое изменение проверяется на отдельной копии. Последние два сохраняют поведение.
MUTATIONS = {
    "bool": ("type(grams) is not int", "not isinstance(grams, int)"),
    "float": ("type(grams) is not int", "type(grams) not in (int, float)"),
    "zero": ("grams < 1", "grams < 0"),
    "negative": ("grams < 1", "grams == 0"),
    "exception": ("raise ValueError", "raise TypeError"),
    "round_down": ("grams + 999", "grams"),
    "extra_unit": ("grams + 999", "grams + 1000"),
    "minimum": ("max(120,", "max(110,"),
    "rate": ("units * 70", "units * 75"),
    "express": ("price += 35", "price += 30"),
    "early_express": ("price += 35", "price = max(120, units * 70 + 35)"),
    "early_discount": ("price - discount", "max(0, price - (35 if express else 0) - discount) + (35 if express else 0)"),
    "discount": ("price - discount", "price"),
    "floor": ("max(0, price - discount)", "price - discount"),
}
EQUIVALENTS = {
    "ceiling": ("(grams + 999) // 1000", "-(-grams // 1000)"),
    "message": ('ValueError("weight")', 'ValueError("grams")'),
}
