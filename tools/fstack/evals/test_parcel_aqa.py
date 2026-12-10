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

    def test_skipped_test_is_not_a_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "test_manifest.py").write_text(
                "import pytest\ndef test_ship_041(): pytest.skip('unavailable')\ndef test_ship_042(): pass\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "unexpected pytest result"):
                parcel_aqa.pytest_run(work, "")
