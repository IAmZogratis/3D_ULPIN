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


# ---------------------------------------------------------------- underground and missing footprints

def _check(report, cid):
    return next(c for c in report["checks"] if c["id"] == cid)


def test_tunnel_without_above_ground_part_is_valid():
    tunnel = {"building_id": "T", "footprint": FOOTPRINT, "ground_elevation": 2, "roof_elevation": 2,
              "is_underground": True,
              "floors": [{"floor_id": "U1", "level_index": -1, "z_min": -23, "z_max": -10}]}
    r = TopologyValidationEngine().validate_building_volume(tunnel, None)
    assert r["overall_status"] == "VALID", r["errors"]
    assert "Subsurface extent 13.0m" in _check(r, "CHK_VERT_BOUNDS")["detail"]
    assert _check(r, "CHK_3D_SOLID")["status"] == "PASS"


def test_twin_bores_at_same_depth_need_review_not_fail():
    twin = {"building_id": "T", "footprint": FOOTPRINT, "ground_elevation": 2, "roof_elevation": 2,
            "is_underground": True,
            "floors": [{"floor_id": "U1", "level_index": -1, "z_min": -23, "z_max": -10},
                       {"floor_id": "U2", "level_index": -2, "z_min": -23, "z_max": -10}]}
    r = TopologyValidationEngine().validate_building_volume(twin, None)
    assert r["overall_status"] == "REVIEW" and "side by side" in r["warnings"][-1]


def test_basement_without_flag_counts_as_underground():
    b = {"building_id": "B", "footprint": FOOTPRINT, "ground_elevation": 900.0, "roof_elevation": 910.0,
         "floors": [{"floor_id": "B1", "level_index": -1, "z_min": 896.5, "z_max": 900.0},
                    {"floor_id": "F0", "level_index": 0, "z_min": 900.0, "z_max": 910.0}]}
    assert TopologyValidationEngine().validate_building_volume(b, None)["overall_status"] == "VALID"
    b["floors"][0].update(z_min=901.0, z_max=904.5)          # basement above ground
    r = TopologyValidationEngine().validate_building_volume(b, None)
    assert r["overall_status"] == "INVALID" and "rises above ground" in " ".join(r["errors"])


def test_missing_footprint_is_skipped_not_invented():
    b = {"building_id": "N", "lat": 12.97, "lon": 77.59, "ground_elevation": 0, "roof_elevation": 30,
         "floors": [{"floor_id": f"F{i}", "level_index": i, "z_min": 3 * i, "z_max": 3 * i + 3} for i in range(10)]}
    r = TopologyValidationEngine().validate_building_volume(b, None)
    for cid in ("CHK_2D_RING", "CHK_2D_AREA", "CHK_3D_SOLID"):
        assert _check(r, cid)["status"] == "SKIP"
    assert r["overall_status"] == "VALID"     # nothing failed; the console shows T1 as UNVERIFIABLE
