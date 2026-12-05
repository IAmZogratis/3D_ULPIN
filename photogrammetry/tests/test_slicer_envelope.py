"""Floors must exactly fill the building envelope; labels must be honest."""
import pytest

from photogrammetry.geometry.vertical_slicer import VerticalPropertySlicer
from photogrammetry.validation.engine import TopologyValidationEngine

FOOTPRINT = [[77.5940, 12.9710], [77.5944, 12.9710], [77.5944, 12.9714], [77.5940, 12.9714]]


def _slice(ground, roof, **kw):
    return VerticalPropertySlicer().slice_building(
        building_id="T-1", country="India", city="bengaluru", footprint=FOOTPRINT,
        ground_elevation=ground, roof_elevation=roof, parent_parcel_id="P", **kw)


@pytest.mark.parametrize("height", [3.0, 4.0, 7.5, 9.0, 10.0, 31.0, 62.4])
def test_floors_fill_envelope_exactly(height):
    res = _slice(900.0, 900.0 + height, has_underground=False, units_per_floor=1)
    floors = sorted(res["floors"], key=lambda f: f["level_index"])
    assert floors[0]["z_min"] == pytest.approx(900.0)
    assert floors[-1]["z_max"] == pytest.approx(900.0 + height)
    for a, b in zip(floors, floors[1:]):
        assert a["z_max"] == pytest.approx(b["z_min"])


def test_explicit_floor_count_wins():
    res = _slice(0.0, 30.0, has_underground=False, units_per_floor=1, floor_count=7)
    assert res["total_floors"] == 7


def test_basement_is_assumed_and_units_carry_confidence():
    res = _slice(0.0, 12.0, has_underground=True, units_per_floor=1, confidence="INFERRED")
    by_ug = {v["is_underground"]: v["confidence"] for v in res["property_volumes"]}
    assert by_ug[True] == "ASSUMED"
    assert by_ug[False] == "INFERRED"


def test_sliced_building_validates_clean():
    res = _slice(900.0, 931.0, has_underground=False, units_per_floor=1)
    report = TopologyValidationEngine().validate_building_volume(
        {"building_id": "T-1", "footprint": FOOTPRINT, "ground_elevation": 900.0,
         "roof_elevation": 931.0, "floors": res["floors"]}, None)
    statuses = {c["id"]: c["status"] for c in report["checks"]}
    assert statuses["CHK_FLOOR_ORDER"] == "PASS"
    assert statuses["CHK_PARCEL_CONTAIN"] == "SKIP"
    assert report["overall_status"] == "VALID"


def test_floor_above_roof_is_caught():
    floors = [{"floor_id": "F0", "level_index": 0, "z_min": 0.0, "z_max": 4.0},
              {"floor_id": "F1", "level_index": 1, "z_min": 4.0, "z_max": 7.0}]
    report = TopologyValidationEngine().validate_building_volume(
        {"building_id": "X", "footprint": FOOTPRINT, "ground_elevation": 0.0, "roof_elevation": 6.0,
         "floors": floors}, None)
    assert report["overall_status"] == "INVALID"
    assert any("outside" in e for e in report["errors"])
