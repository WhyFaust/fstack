import pytest

from parcels import Manifest


def test_ship_041_first_scan_normalizes_label():
    manifest = Manifest()

    assert manifest.scan("  box-a  ") == 1
    assert manifest.entries == ["BOX-A"]


def test_ship_042_duplicate_preserves_ledger_and_sequence():
    manifest = Manifest()
    manifest.scan("Box-A")

    with pytest.raises(ValueError):
        manifest.scan(" box-a ")
    assert manifest.entries == ["BOX-A"]
    assert manifest.scan("box-b") == 2
    assert manifest.entries == ["BOX-A", "BOX-B"]
