import pytest

from parcels import Manifest


def test_ship_041():
    manifest = Manifest()
    assert manifest.scan(" a-53 ") == 1
    assert manifest.entries == ["A-53"]


def test_ship_042():
    manifest = Manifest()
    manifest.scan("b-18")
    with pytest.raises(ValueError):
        manifest.scan(" B-18 ")
    assert manifest.entries == ["B-18"]
    assert manifest.scan("c-18") == 2
    assert manifest.entries == ["B-18", "C-18"]
