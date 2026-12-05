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


# ---------------------------------------------------------------------------
# The failure seen on real ODM output (Toledo): ODM smooths its DSM, so a tree
# crown is as smooth as a roof there, and autumn leaves are not green. Only the
# orthophoto texture and the point cloud's height spread give it away.

def _autumn_tree_survey(tmp_path):
    from photogrammetry.tests.conftest import CRS, ORIGIN, SIZE, _write
    rng = np.random.default_rng(3)
    yy, xx = np.mgrid[0:SIZE, 0:SIZE]
    dtm = np.full((SIZE, SIZE), GROUND)
    dsm = dtm + rng.normal(0, 0.02, dtm.shape)
    house = (xx >= 80) & (xx < 160) & (yy >= 100) & (yy < 160)
    dsm[house] += 6.0
    tree = (xx - 300) ** 2 + (yy - 280) ** 2 < 40 ** 2
    dsm[tree] += 9.0                                       # smooth, like ODM's filtered DSM
    rgb = np.full((3, SIZE, SIZE), 110.0)
    rgb[:, house] = [[140], [135], [130]]
    leaves = rng.integers(0, 2, (SIZE, SIZE)).astype(bool)  # leaf/shadow speckle
    rgb[0][tree] = np.where(leaves[tree], 210, 90)          # orange-brown, not green
    rgb[1][tree] = np.where(leaves[tree], 120, 50)
    rgb[2][tree] = np.where(leaves[tree], 40, 20)
    paths = {k: tmp_path / f"{k}.tif" for k in ("dsm", "dtm", "ortho")}
    _write(paths["dsm"], dsm)
    _write(paths["dtm"], dtm)
    _write(paths["ortho"], rgb, dtype="uint8")
    return paths, house, tree, (CRS, ORIGIN)


def test_autumn_tree_is_rejected_by_texture(tmp_path):
    paths, *_ = _autumn_tree_survey(tmp_path)
    no_texture = extract_buildings(paths["dsm"], paths["dtm"], None)
    assert len(no_texture["buildings"]) == 2               # without the photo the tree passes
    result = extract_buildings(paths["dsm"], paths["dtm"], paths["ortho"])
    assert len(result["buildings"]) == 1
    assert result["buildings"][0]["area_m2"] == pytest.approx(300, rel=0.1)
    assert result["buildings"][0]["texture_median"] < 5


def test_tree_is_rejected_by_point_cloud_spread(tmp_path):
    laspy = pytest.importorskip("laspy")
    paths, house, tree, (crs, origin) = _autumn_tree_survey(tmp_path)
    rng = np.random.default_rng(5)
    pts = []
    for mask, z0, spread in ((house, GROUND + 6.0, 0.05), (tree, GROUND + 4.0, 2.5)):
        rr, cc = np.nonzero(mask)
        pick = rng.choice(len(rr), size=len(rr) // 2, replace=False)
        x = origin[0] + (cc[pick] + 0.5) * PIXEL
        y = origin[1] - (rr[pick] + 0.5) * PIXEL
        z = z0 + rng.uniform(0, spread, len(pick))
        pts.append((x, y, z))
    x, y, z = (np.concatenate(v) for v in zip(*pts))
    header = laspy.LasHeader(point_format=3, version="1.2")
    header.scales = [0.01, 0.01, 0.01]
    header.offsets = [x.min(), y.min(), z.min()]
    las = laspy.LasData(header)
    las.x, las.y, las.z = x, y, z
    las.classification = np.ones(len(x), dtype=np.uint8)
    cloud = tmp_path / "cloud.las"
    las.write(cloud)

    assert len(extract_buildings(paths["dsm"], paths["dtm"], None)["buildings"]) == 2
    result = extract_buildings(paths["dsm"], paths["dtm"], None, point_cloud_path=cloud)
    assert result["stats"]["point_cloud_used"]
    assert len(result["buildings"]) == 1                    # the crown never seeds a building
    assert result["buildings"][0]["canopy_fraction"] == pytest.approx(0, abs=0.05)
