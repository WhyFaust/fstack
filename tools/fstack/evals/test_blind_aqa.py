from pathlib import Path
import tempfile
import unittest

import blind_aqa


class BlindAqaChecks(unittest.TestCase):
    def test_recorded_suites_and_controls(self):
        observations = blind_aqa.replay()
        all_mutations = tuple(name for name, *_ in blind_aqa.MUTATIONS)
        for tag, row in observations.items():
            with self.subTest(tag=tag):
                self.assertEqual(row, blind_aqa.Score(True, True, () if tag == "negative" else all_mutations))

    def test_skipped_test_is_not_a_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "test_manifest.py").write_text(
                "import pytest\ndef test_ship_041(): pytest.skip('unavailable')\ndef test_ship_042(): pass\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "unexpected pytest result"):
                blind_aqa.pytest_run(work, "")
