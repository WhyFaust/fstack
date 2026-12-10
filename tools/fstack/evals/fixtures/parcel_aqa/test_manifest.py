import pytest

from parcels import Manifest


def test_ship_041_scan_records_normalized_label_once():
    manifest = Manifest()

    assert manifest.scan("  box-17  ") == 1
    assert manifest.entries == ["BOX-17"]


def test_ship_042_duplicate_preserves_ledger_and_sequence():
    manifest = Manifest()
    assert manifest.scan("BOX-17") == 1
    assert manifest.entries == ["BOX-17"]

    with pytest.raises(ValueError):
        manifest.scan("  Box-17  ")

    assert manifest.entries == ["BOX-17"]
    assert manifest.scan("BOX-28") == 2
    assert manifest.entries == ["BOX-17", "BOX-28"]
