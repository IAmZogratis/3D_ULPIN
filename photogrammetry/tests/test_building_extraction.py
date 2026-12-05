"""Building extraction on a synthetic survey: one flat-roofed house, one tree."""
import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from rasterio.transform import from_origin

from photogrammetry.tests.conftest import GROUND, PIXEL

from photogrammetry.geometry.building_extraction import ExtractionParams, extract_buildings

def test_finds_house_and_rejects_tree(survey):
    result = extract_buildings(survey["dsm"], survey["dtm"], survey["ortho"])
    buildings = result["buildings"]
    assert len(buildings) == 1, buildings
    b = buildings[0]
    assert b["area_m2"] == pytest.approx(300, rel=0.08)
    assert b["height"] == pytest.approx(9.0, abs=0.3)
    assert b["ground_elevation"] == pytest.approx(GROUND + 0.01 * 120 * PIXEL, abs=0.5)
    assert b["estimated_floors"] == 3
    assert b["confidence"] > 0.7
    # footprint is lon/lat in south India (UTM 43N), unclosed ring
    lon, lat = b["centroid"]
    assert 76 < lon < 78 and 12 < lat < 14
    assert b["footprint"][0] != b["footprint"][-1]


def test_roughness_alone_rejects_tree_without_orthophoto(survey):
    result = extract_buildings(survey["dsm"], survey["dtm"], None)
    assert len(result["buildings"]) == 1


def test_min_height_filters_low_structures(survey):
    result = extract_buildings(survey["dsm"], survey["dtm"], survey["ortho"],
                               ExtractionParams(min_height_m=10.0))
    assert result["buildings"] == []


def test_rejects_geographic_crs(tmp_path):
    path = tmp_path / "geo.tif"
    with rasterio.open(path, "w", driver="GTiff", width=4, height=4, count=1, dtype="float32",
                       crs="EPSG:4326", transform=from_origin(77, 13, 1e-5, 1e-5)) as dst:
        dst.write(np.zeros((1, 4, 4), dtype="float32"))
    with pytest.raises(ValueError, match="projected"):
        extract_buildings(path, path)
