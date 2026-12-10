from pathlib import Path
import tempfile
import unittest

import parcel_aqa


class ParcelAqaChecks(unittest.TestCase):
    def test_codex_suite_and_negative_control(self):
        observations = parcel_aqa.replay()
        all_mutations = tuple(name for name, *_ in parcel_aqa.MUTATIONS)
        for tag, row in observations.items():
            with self.subTest(tag=tag):
                self.assertEqual(row, parcel_aqa.Score(True, True, () if tag == "Контроль" else all_mutations))

    def test_aqa_checks_the_selected_record_instead_of_the_first_record(self):
        fixture = parcel_aqa.FIXTURE
        product = (fixture / "parcels.py").read_text(encoding="utf-8")
        source = (fixture / "test_manifest.py").read_text(encoding="utf-8")
        target = "if label in self.entries:"
        self.assertEqual(product.count(target), 1)
        broken = product.replace(target, "if self.entries and label == self.entries[0]:")
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            path = work / "test_manifest.py"
            path.write_text(source, encoding="utf-8")
            self.assertEqual(parcel_aqa.pytest_run(work, broken), {"041": False, "042": False})

            path.write_text(source + """
    with pytest.raises(ValueError):
        manifest.scan("BOX-28")
    assert manifest.entries == ["BOX-17", "BOX-28"]
""", encoding="utf-8")
            self.assertEqual(parcel_aqa.pytest_run(work, product), {"041": False, "042": False})
            self.assertEqual(parcel_aqa.pytest_run(work, broken), {"041": False, "042": True})

    def test_skipped_test_is_not_a_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "test_manifest.py").write_text(
                "import pytest\ndef test_ship_041(): pytest.skip('unavailable')\ndef test_ship_042(): pass\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "unexpected pytest result"):
                parcel_aqa.pytest_run(work, "")
