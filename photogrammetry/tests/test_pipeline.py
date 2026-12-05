import json

import pytest

pytest.importorskip("rasterio")

from photogrammetry.pipeline import process_products, products_from_dir


def test_process_products_writes_records_and_geojson(survey, tmp_path):
    products = {"dsm": survey["dsm"], "dtm": survey["dtm"], "orthophoto": survey["ortho"]}
    out = tmp_path / "out"
    result = process_products(products, out, "ABC123", "bengaluru", "IN", odm_meta={"uuid": "u1"})

    assert len(result["buildings"]) == 1
    rec = result["buildings"][0]
    assert rec["building_id"] == "BEN-UAV-ABC123-000"
    assert rec["prototype_3d_id"].startswith("3D-IN-BEN-")
    assert rec["confidence_class"] == "DERIVED"
    assert rec["provenance"]["legal_status"].startswith("NOT A LEGAL BOUNDARY")
    assert rec["validation"]["overall_status"] == "VALID"
    assert all(v["confidence"] == "INFERRED" for v in rec["property_volumes"])
    assert not any(f["is_underground"] for f in rec["floors"])
    assert rec["floors"][-1]["z_max"] == pytest.approx(rec["ground_elevation"] + rec["height"], abs=0.01)

    gj = json.loads((out / "buildings.geojson").read_text())
    ring = gj["features"][0]["geometry"]["coordinates"][0]
    assert ring[0] == ring[-1]
    assert json.loads((out / "buildings.json").read_text())["survey_id"] == "ABC123"


def test_identifiers_are_deterministic(survey, tmp_path):
    products = {"dsm": survey["dsm"], "dtm": survey["dtm"], "orthophoto": survey["ortho"]}
    a = process_products(products, tmp_path / "a", "S1", "bengaluru")["buildings"][0]["prototype_3d_id"]
    b = process_products(products, tmp_path / "b", "S1", "bengaluru")["buildings"][0]["prototype_3d_id"]
    assert a == b


def test_products_from_dir_requires_dems(tmp_path):
    (tmp_path / "odm_dem").mkdir()
    (tmp_path / "odm_dem" / "dsm.tif").write_bytes(b"x")
    with pytest.raises(FileNotFoundError, match="dtm"):
        products_from_dir(tmp_path)
