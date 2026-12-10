import pytest

from parcels import Manifest


def test_ship_041_records_normalized_label():
    ledger = Manifest()

    assert ledger.scan("  box-a  ") == 1
    assert ledger.entries == ["BOX-A"]


def test_ship_042_duplicate_does_not_consume_scan_number():
    ledger = Manifest()
    ledger.scan("BOX-A")

    with pytest.raises(ValueError):
        ledger.scan(" box-a ")

    assert ledger.entries == ["BOX-A"]
    assert ledger.scan("BOX-B") == 2
    assert ledger.entries == ["BOX-A", "BOX-B"]
