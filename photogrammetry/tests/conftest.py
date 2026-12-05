"""Shared fixtures: a synthetic ODM survey (DSM, DTM, orthophoto) in UTM 43N."""
import numpy as np
import pytest

PIXEL = 0.25            # metres
SIZE = 400              # 100 m x 100 m
ORIGIN = (650000.0, 1435000.0)   # UTM 43N, around Bengaluru
CRS = "EPSG:32643"
GROUND = 900.0


def _write(path, bands, dtype="float32"):
    import rasterio
    from rasterio.transform import from_origin
    if bands.ndim == 2:
        bands = bands[None]
    with rasterio.open(path, "w", driver="GTiff", width=SIZE, height=SIZE, count=bands.shape[0],
                       dtype=dtype, crs=CRS, transform=from_origin(*ORIGIN, PIXEL, PIXEL),
                       nodata=None) as dst:
        dst.write(bands.astype(dtype))


@pytest.fixture
def survey(tmp_path):
    rasterio = pytest.importorskip("rasterio")
    rng = np.random.default_rng(7)
    yy, xx = np.mgrid[0:SIZE, 0:SIZE]
    # gentle terrain slope
    dtm = GROUND + 0.01 * xx * PIXEL
    dsm = dtm + rng.normal(0, 0.03, dtm.shape)

    # house: 20 m x 15 m, 9 m tall, flat roof
    house = (xx >= 80) & (xx < 160) & (yy >= 100) & (yy < 160)
    dsm[house] = dtm[house] + 9.0 + rng.normal(0, 0.03, house.sum())

    # tree: round, 7 m tall, very bumpy crown, green
    tree = (xx - 300) ** 2 + (yy - 280) ** 2 < 40 ** 2
    dsm[tree] = dtm[tree] + 7.0 + rng.normal(0, 1.8, tree.sum())

    rgb = np.full((3, SIZE, SIZE), 120.0)
    rgb[:, house] = [[150], [140], [135]]     # grey roof
    rgb[0][tree], rgb[1][tree], rgb[2][tree] = 60, 140, 50

    paths = {k: tmp_path / f"{k}.tif" for k in ("dsm", "dtm", "ortho")}
    _write(paths["dsm"], dsm)
    _write(paths["dtm"], dtm)
    _write(paths["ortho"], rgb, dtype="uint8")
    return paths


