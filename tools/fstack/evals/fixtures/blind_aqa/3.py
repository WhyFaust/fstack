import pytest

from parcels import Manifest


def test_ship_041_records_normalized_label():
    manifest = Manifest()

    assert manifest.scan("  box-a  ") == 1
    assert manifest.entries == ["BOX-A"]


def test_ship_042_duplicate_does_not_consume_scan_number():
    manifest = Manifest()
    manifest.scan("Box-A")

    with pytest.raises(ValueError):
        manifest.scan(" box-a ")

    assert manifest.entries == ["BOX-A"]
    assert manifest.scan("Box-B") == 2
    assert manifest.entries == ["BOX-A", "BOX-B"]
