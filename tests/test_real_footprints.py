"""Real Overture outlines on pilot buildings; synthetic placeholders labelled as such."""
import json
from pathlib import Path

import pytest
from shapely.geometry import Point, Polygon

from backend.ingestion.provenance import LedgerStore, ProvenanceRecord
from photogrammetry.validation.engine import TopologyValidationEngine
from services.api import store

DATA = Path(__file__).resolve().parents[1] / "data"


def test_attached_footprints_are_valid_and_attributed():
    if not (DATA / "real" / "pilot_footprints_overture.geojson").exists():
        pytest.skip("footprint file not generated")
    attached = [b for bs in store.BUILDINGS_DB.values() for b in bs if b.get("footprint_source")]
    assert len(attached) == store.FOOTPRINTS_ATTACHED > 0
    for b in attached:
        poly = Polygon(b["footprint"])
        assert poly.is_valid and len(b["footprint"]) >= 3
        src = b["footprint_source"]
        assert src["dataset"] == "Overture Maps buildings" and src["overture_id"] and src["upstream"]
        if src["match"] == "contains":
            assert poly.contains(Point(b["lon"], b["lat"]))
        else:
            assert src["distance_m"] <= 15


def test_matched_building_geometry_now_verifiable():
    b = next((b for bs in store.BUILDINGS_DB.values() for b in bs if b.get("footprint_source")), None)
    if b is None:
        pytest.skip("no footprints attached")
    r = TopologyValidationEngine().validate_building_volume(b, None)
    checks = {c["id"]: c["status"] for c in r["checks"]}
    assert checks["CHK_2D_RING"] == "PASS" and checks["CHK_2D_AREA"] == "PASS"


def test_unverified_hero_records_ingest_as_unverified(tmp_path):
    index = json.loads((DATA / "PROVENANCE_INDEX.json").read_text())
    heroes = [e for e in index if e["file_path"].endswith("_hero_tower.json")]
    assert len(heroes) == 4
    ledger = LedgerStore(str(tmp_path / "ledger.db"))
    for e in heroes:
        assert e["data_provenance"] == "UNVERIFIED"
        assert json.loads((DATA.parent / e["file_path"]).read_text())["data_provenance"] == "UNVERIFIED"
        ledger.log(ProvenanceRecord(e["source_id"], e["file_path"], "UNVERIFIED", e["crs"], e["datum"],
                                    None, None, e["license"], "2026-12-06T00:00:00Z"))
        assert ledger.get(e["source_id"]).data_provenance == "UNVERIFIED"


def test_placeholder_data_is_not_labelled_real():
    for z in ("mz1", "mz2", "bz1", "bz2"):
        fc = json.loads((DATA / "real" / f"{z}_overture_footprints.geojson").read_text())
        assert {f["properties"]["data_provenance"] for f in fc["features"]} == {"SYNTHETIC"}
        assert json.loads((DATA / "real" / f"bhuvan_dem_{z}.json").read_text())["data_provenance"] == "METADATA_ONLY"
    index = json.loads((DATA / "PROVENANCE_INDEX.json").read_text())
    assert all(e["data_provenance"] != "REAL" for e in index if "_overture_footprints" in e["file_path"])
