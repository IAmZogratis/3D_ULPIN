import json

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from photogrammetry.api import jobs_routes
from photogrammetry.jobs import JobManager
from photogrammetry.overlays import build_overlays, orthophoto_overlay
from photogrammetry.pipeline import process_products
from photogrammetry.tests.test_jobs import OK_PREFLIGHT, FakeODM, _photos, _wait


def test_orthophoto_is_warped_to_wgs84_png(survey, tmp_path):
    meta = orthophoto_overlay(survey["ortho"], tmp_path, max_px=200)
    png = tmp_path / meta["path"]
    img = Image.open(png)
    assert img.mode == "RGBA" and max(img.size) == 200
    w, s, e, n = meta["bounds"]
    assert 76 < w < e < 78 and 12 < s < n < 14            # lon/lat, not UTM metres
    assert (e - w) * 108_000 == pytest.approx(100, rel=0.05)   # the 100 m survey width
    alpha = np.asarray(img)[..., 3]
    assert alpha.max() == 255


def test_overlays_in_pipeline_result(survey, tmp_path):
    products = {"dsm": survey["dsm"], "dtm": survey["dtm"], "orthophoto": survey["ortho"]}
    result = process_products(products, tmp_path, "S", "bengaluru")
    ov = result["overlays"]
    assert ov["orthophoto"]["path"] == "overlays/orthophoto.png"
    assert ov["ground_elevation"] == pytest.approx(result["buildings"][0]["ground_elevation"])
    assert "tileset" not in ov                       # no 3D Tiles in these products


def test_tileset_overlay_and_route(survey, tmp_path, monkeypatch):
    fake = FakeODM(survey)
    mgr = JobManager(tmp_path / "runs", client_factory=fake, poll_s=0.01, preflight=OK_PREFLIGHT)
    job = mgr.create_from_uploads(_photos(), "s", "c")
    tiles = mgr.job_dir(job.id) / "odm" / "3d_tiles" / "model"
    tiles.mkdir(parents=True)
    (tiles / "tileset.json").write_text(json.dumps({"asset": {"version": "1.0"}, "geometricError": 1}))
    (tiles / "0.b3dm").write_bytes(b"b3dm")
    (mgr.job_dir(job.id) / "secret.txt").write_text("no")
    mgr.start(job.id)
    _wait(mgr, job.id)

    jobs_routes.set_manager(mgr)
    try:
        app = FastAPI()
        app.include_router(jobs_routes.router)
        client = TestClient(app)
        ov = client.get(f"/api/drone/jobs/{job.id}/overlays").json()
        assert ov["tileset"]["path"] == "model/tileset.json"
        assert client.get(f"/api/drone/jobs/{job.id}/tiles/model/tileset.json").json()["geometricError"] == 1
        assert client.get(f"/api/drone/jobs/{job.id}/tiles/model/0.b3dm").content == b"b3dm"
        assert client.get(f"/api/drone/jobs/{job.id}/tiles/../../secret.txt").status_code == 404
        assert client.get(f"/api/drone/jobs/{job.id}/tiles/..%2F..%2Fsecret.txt").status_code == 404
        png = client.get(f"/api/drone/jobs/{job.id}/overlays/orthophoto.png")
        assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    finally:
        jobs_routes.set_manager(None)


def test_overlays_built_on_demand_for_old_jobs(survey, tmp_path):
    fake = FakeODM(survey)
    mgr = JobManager(tmp_path / "runs", client_factory=fake, poll_s=0.01, preflight=OK_PREFLIGHT)
    job = mgr.create_from_uploads(_photos(), "s", "c")
    mgr.start(job.id)
    _wait(mgr, job.id)
    path = mgr.job_dir(job.id) / "buildings.json"
    data = json.loads(path.read_text())
    data.pop("overlays")                             # as written before overlays existed
    path.write_text(json.dumps(data))
    assert mgr.overlays(job.id)["orthophoto"]["bounds"]
    assert "overlays" in json.loads(path.read_text())


def test_build_overlays_never_raises(tmp_path):
    bad = tmp_path / "bad.tif"
    bad.write_bytes(b"not a tiff")
    ov = build_overlays({"orthophoto": bad}, tmp_path, {"buildings": []})
    assert "orthophoto_error" in ov and ov["center"] is None
