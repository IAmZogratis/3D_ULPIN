"""Job lifecycle and HTTP API against a fake NodeODM (no network, no Docker)."""
import io
import shutil
import threading
import time

import pytest

pytest.importorskip("rasterio")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from photogrammetry.api import jobs_routes
from photogrammetry.ingestion.odm_client import TaskInfo, TaskStatus
from photogrammetry.jobs import JobError, JobManager


def OK_PREFLIGHT(folder):
    return {"ok": True, "errors": [], "warnings": [], "stats": {"photos": 6}}


class FakeODM:
    """Completes a task after `steps` polls and serves the synthetic survey as products."""

    def __init__(self, survey, steps=2, fail=False, online=True):
        self.survey, self.steps, self.fail, self.online = survey, steps, fail, online
        self.polls = 0
        self.uploaded = []
        self.canceled = []
        self.gate = threading.Event()
        self.gate.set()

    def __call__(self):
        return self

    def check_health(self):
        if not self.online:
            return {"online": False, "error": "connection refused"}
        return {"online": True, "info": {"engineVersion": "9.9.9", "cpuCores": 8,
                                         "totalMemory": 16 * 1024 ** 3, "availableMemory": 8 * 1024 ** 3}}

    def create_task(self, files, options=None, name="", on_upload=None, **_):
        self.uploaded = [f.name for f in files]
        self.options = options
        if on_upload:
            on_upload(len(files), len(files))
        return "odm-uuid-1"

    def task_info(self, uuid):
        self.gate.wait(5)
        self.polls += 1
        if self.fail:
            code = TaskStatus.FAILED
        else:
            code = TaskStatus.COMPLETED if self.polls >= self.steps else TaskStatus.RUNNING
        return TaskInfo(uuid, code, min(100.0, 50.0 * self.polls), 5, 1000, "boom" if self.fail else None, {})

    def task_output(self, uuid, line=0):
        return ["running DensifyPointCloud"] if line == 0 else []

    def download_products(self, uuid, dest):
        for key, rel in (("dsm", "odm_dem/dsm.tif"), ("dtm", "odm_dem/dtm.tif"),
                         ("ortho", "odm_orthophoto/odm_orthophoto.tif")):
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(self.survey[key], target)
        return {}

    def cancel(self, uuid):
        self.canceled.append(uuid)

    def remove(self, uuid):
        pass


def _photos(n=6):
    return [(f"DJI_{i:04d}.JPG", io.BytesIO(b"\xff\xd8" + b"x" * 100)) for i in range(n)]


def _wait(mgr, job_id, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        job = mgr.get(job_id)
        if job.status in ("COMPLETED", "FAILED", "CANCELED"):
            return job
        time.sleep(0.02)
    raise AssertionError(f"job stuck in {mgr.get(job_id).status}")


@pytest.fixture
def make_manager(tmp_path, survey):
    def make(**kw):
        fake = FakeODM(survey, **kw)
        return JobManager(tmp_path / "runs", client_factory=fake, poll_s=0.01, preflight=OK_PREFLIGHT), fake
    return make


def test_upload_job_runs_to_completion(make_manager):
    mgr, fake = make_manager()
    job = mgr.create_from_uploads(_photos(), "Test survey", "Bengaluru", "in", "lite")
    assert job.image_count == 6 and job.city == "bengaluru" and job.country_code == "IN"
    mgr.start(job.id)
    job = _wait(mgr, job.id)
    assert job.status == "COMPLETED", job.error
    assert job.progress == 100 and job.building_count == 1
    assert job.odm_engine_version == "9.9.9"
    assert {o["name"]: o["value"] for o in fake.options}["skip-3dmodel"] is True   # lite profile
    result = mgr.result(job.id)
    assert result["buildings"][0]["provenance"]["profile"] == "lite"


def test_rejects_too_few_photos_and_bad_types(make_manager):
    mgr, _ = make_manager()
    with pytest.raises(JobError, match="at least 5"):
        mgr.create_from_uploads(_photos(3), "s", "c")
    with pytest.raises(JobError, match="not a supported"):
        mgr.create_from_uploads([("evil.sh", io.BytesIO(b"#!"))], "s", "c")
    assert mgr.list() == []          # failed creations leave nothing behind


def test_filenames_are_sanitised(make_manager):
    mgr, _ = make_manager()
    photos = _photos(5) + [("../../etc/passwd.jpg", io.BytesIO(b"\xff\xd8"))]
    job = mgr.create_from_uploads(photos, "s", "c")
    names = [p.name for p in (mgr.job_dir(job.id) / "images").iterdir()]
    assert "passwd.jpg" in names
    assert all("/" not in n and ".." not in n for n in names)


def test_failure_is_recorded(make_manager):
    mgr, _ = make_manager(fail=True)
    job = mgr.create_from_uploads(_photos(), "s", "c")
    mgr.start(job.id)
    job = _wait(mgr, job.id)
    assert job.status == "FAILED" and "boom" in job.error


def test_offline_worker_fails_clearly(make_manager):
    mgr, _ = make_manager(online=False)
    job = mgr.create_from_uploads(_photos(), "s", "c")
    mgr.start(job.id)
    job = _wait(mgr, job.id)
    assert job.status == "FAILED" and "offline" in job.error


def test_cancel_while_processing(make_manager):
    mgr, fake = make_manager(steps=10_000)
    job = mgr.create_from_uploads(_photos(), "s", "c")
    mgr.start(job.id)
    end = time.time() + 5
    while mgr.get(job.id).status != "PROCESSING" and time.time() < end:
        time.sleep(0.01)
    mgr.cancel(job.id)
    job = _wait(mgr, job.id)
    assert job.status == "CANCELED"
    assert fake.canceled == ["odm-uuid-1"]


def test_jobs_survive_restart_and_resume(make_manager, tmp_path, survey):
    mgr, fake = make_manager(steps=3)
    fake.gate.clear()                                   # hold the worker on its first poll
    job = mgr.create_from_uploads(_photos(), "s", "c")
    mgr.start(job.id)
    end = time.time() + 5
    while mgr.get(job.id).odm_uuid is None and time.time() < end:
        time.sleep(0.01)

    fake2 = FakeODM(survey, steps=1)
    mgr2 = JobManager(tmp_path / "runs", client_factory=fake2, poll_s=0.01, preflight=OK_PREFLIGHT)   # "restarted API"
    assert mgr2.get(job.id).odm_uuid == "odm-uuid-1"
    assert mgr2.resume_incomplete() == [job.id]
    assert fake2.uploaded == []                        # re-attached, did not re-upload
    assert _wait(mgr2, job.id).status == "COMPLETED"
    fake.gate.set()


def test_reextract_with_stricter_threshold(make_manager):
    mgr, _ = make_manager()
    job = mgr.create_from_uploads(_photos(), "s", "c")
    mgr.start(job.id)
    _wait(mgr, job.id)
    result = mgr.reextract(job.id, {"min_height_m": 20.0})
    assert result["buildings"] == []
    assert mgr.get(job.id).extraction["min_height_m"] == 20.0


def test_sample_dataset_job(tmp_path, survey):
    samples = tmp_path / "samples" / "demo" / "images"
    samples.mkdir(parents=True)
    for i in range(6):
        (samples / f"IMG_{i}.JPG").write_bytes(b"\xff\xd8x")
    fake = FakeODM(survey)
    mgr = JobManager(tmp_path / "runs", client_factory=fake, samples_dir=tmp_path / "samples", poll_s=0.01,
                     preflight=OK_PREFLIGHT)
    assert mgr.list_samples() == [{"name": "demo", "image_count": 6, "size_mb": 0.0}]
    job = mgr.create_from_sample("demo", None, "toledo", "US", "standard")
    assert (mgr.job_dir(job.id) / "images" / "IMG_0.JPG").is_symlink()
    with pytest.raises(JobError, match="Unknown sample"):
        mgr.create_from_sample("../etc", None, "x")


# ---------------------------------------------------------------- HTTP


@pytest.fixture
def api(make_manager, monkeypatch):
    mgr, fake = make_manager()
    jobs_routes.set_manager(mgr)
    monkeypatch.setattr(jobs_routes, "ODMClient", fake)
    app = FastAPI()
    app.include_router(jobs_routes.router)
    yield TestClient(app), mgr
    jobs_routes.set_manager(None)


def test_http_upload_poll_result_publish(api, monkeypatch):
    client, mgr = api
    from photogrammetry.api import publish
    store = {}
    monkeypatch.setattr(publish, "BUILDINGS_DB", store)

    files = [("photos", (name, data.getvalue(), "image/jpeg")) for name, data in _photos()]
    r = client.post("/api/drone/jobs", files=files, data={"name": "HTTP", "city": "mumbai", "profile": "lite"})
    assert r.status_code == 201, r.text
    job_id = r.json()["id"]
    _wait(mgr, job_id)

    r = client.get(f"/api/drone/jobs/{job_id}")
    assert r.json()["status"] == "COMPLETED"
    assert client.get(f"/api/drone/jobs/{job_id}/result").json()["buildings"][0]["height"] > 8
    gj = client.get(f"/api/drone/jobs/{job_id}/buildings.geojson")
    assert gj.status_code == 200 and gj.json()["type"] == "FeatureCollection"

    r = client.post(f"/api/drone/jobs/{job_id}/publish")
    assert r.json() == {"published": 1, "city": "mumbai"}
    b = store["mumbai"][0]
    assert b["footprint"] and b["confidence"] == "DERIVED" and b["photogrammetry_job"] == job_id
    client.post(f"/api/drone/jobs/{job_id}/publish")
    assert len(store["mumbai"]) == 1                      # re-publish replaces, not duplicates


def test_http_errors(api):
    client, _ = api
    assert client.get("/api/drone/jobs/nope").status_code == 404
    assert client.get("/api/drone/jobs/0123456789ab").status_code == 404
    files = [("photos", (n, d.getvalue(), "image/jpeg")) for n, d in _photos()]
    r = client.post("/api/drone/jobs", files=files, data={"profile": "insane"})
    assert r.status_code == 400 and "lite" in r.json()["detail"]


def test_http_profiles_and_hardware(api):
    client, _ = api
    profiles = client.get("/api/drone/profiles").json()
    assert profiles["order"] == ["lite", "standard", "high", "ultra"]
    hw = client.get("/api/drone/hardware", params={"images": 87}).json()
    assert hw["worker_online"] and hw["sized_against"] == "worker"
    assert hw["recommendation"]["recommended"] in profiles["order"]


def test_crs_convert_bengaluru(api):
    client, _ = api
    r = client.get("/api/drone/crs/convert", params={"lat": 12.9716, "lon": 77.5946}).json()
    assert r["epsg"] == 32643 and r["name"].endswith("43N")
    assert r["easting"] == pytest.approx(781_481, abs=5)            # old UI computed lon*10000+1234.5
    assert r["northing"] == pytest.approx(1_435_426, abs=5)
    r = client.get("/api/drone/crs/convert", params={"lat": 12.9716, "lon": 77.5946, "epsg": 7755}).json()
    assert r["epsg"] == 7755
    assert client.get("/api/drone/crs/convert", params={"lat": 1, "lon": 1, "epsg": 4326}).status_code == 400


# ---------------------------------------------------------------- failures and retry

def test_out_of_memory_suggests_lighter_profile_and_retry_runs(make_manager, monkeypatch):
    from photogrammetry.jobs import diagnose_failure
    mgr, fake = make_manager(fail=True)
    monkeypatch.setattr(fake, "task_info", lambda uuid: TaskInfo(uuid, TaskStatus.FAILED, 60.0, 6, 1, "Not enough memory", {}))
    job = mgr.create_from_uploads(_photos(), "big", "c", profile="high")
    mgr.start(job.id)
    job = _wait(mgr, job.id)
    assert job.status == "FAILED"
    assert job.failure["kind"] == "out_of_memory" and job.failure["suggested_profile"] == "standard"

    fake.fail = False
    monkeypatch.undo()
    retry = mgr.retry(job.id)
    assert retry.profile == "standard" and retry.retry_of == job.id and retry.image_count == 6
    old_img = next((mgr.job_dir(job.id) / "images").iterdir())
    new_img = mgr.job_dir(retry.id) / "images" / old_img.name
    assert new_img.stat().st_ino == old_img.stat().st_ino            # hard link, no copy
    mgr.delete(job.id)
    assert new_img.exists()                                          # survives the original's deletion
    assert _wait(mgr, retry.id).status == "COMPLETED"

    assert diagnose_failure("Child returned 137", "lite")["suggested_profile"] is None
    assert diagnose_failure("NodeODM worker is offline", "standard")["kind"] == "worker_offline"
    assert diagnose_failure("Not enough features to reconstruct", "standard")["kind"] == "reconstruction"


def test_retry_rules(make_manager):
    mgr, fake = make_manager(steps=10_000)
    job = mgr.create_from_uploads(_photos(), "s", "c")
    mgr.start(job.id)
    with pytest.raises(JobError, match="only finished"):
        mgr.retry(job.id)
    mgr.cancel(job.id)
    _wait(mgr, job.id)
    with pytest.raises(KeyError):
        mgr.retry(job.id, "insane")
    assert mgr.retry(job.id, "lite").profile == "lite"


def test_http_retry(api):
    client, mgr = api
    files = [("photos", (n, d.getvalue(), "image/jpeg")) for n, d in _photos()]
    job_id = client.post("/api/drone/jobs", files=files, data={"profile": "standard"}).json()["id"]
    _wait(mgr, job_id)
    r = client.post(f"/api/drone/jobs/{job_id}/retry", json={"profile": "lite"})
    assert r.status_code == 201 and r.json()["profile"] == "lite" and r.json()["retry_of"] == job_id


# ---------------------------------------------------------------- flaky worker

def test_dropped_connections_while_polling_do_not_fail_the_job(make_manager, monkeypatch):
    import requests
    mgr, fake = make_manager(steps=2)
    real = fake.task_info
    drops = {"n": 0}

    def flaky(uuid):
        if drops["n"] < 3:                                # what a busy NodeODM did on the real run
            drops["n"] += 1
            raise requests.ConnectionError("Remote end closed connection without response")
        return real(uuid)

    monkeypatch.setattr(fake, "task_info", flaky)
    job = mgr.create_from_uploads(_photos(), "s", "c")
    mgr.start(job.id)
    job = _wait(mgr, job.id)
    assert job.status == "COMPLETED", job.error
    assert drops["n"] == 3


def test_worker_gone_for_too_long_fails_clearly(make_manager, monkeypatch):
    import requests
    mgr, fake = make_manager()
    mgr.max_unreachable_s = 0.05

    def down(uuid):
        raise requests.ConnectionError("refused")

    monkeypatch.setattr(fake, "task_info", down)
    job = mgr.create_from_uploads(_photos(), "s", "c")
    mgr.start(job.id)
    job = _wait(mgr, job.id)
    assert job.status == "FAILED" and "not reachable" in job.error
    assert job.failure["kind"] == "worker_offline"


# ---------------------------------------------------------------- deployment guards

def test_active_job_limit(make_manager):
    mgr, fake = make_manager(steps=10_000)
    mgr.max_active_jobs = 2
    a = mgr.create_from_uploads(_photos(), "a", "c")
    mgr.start(a.id)
    b = mgr.create_from_uploads(_photos(), "b", "c")
    mgr.start(b.id)
    with pytest.raises(JobError, match="already running"):
        mgr.create_from_uploads(_photos(), "c", "c")
    mgr.cancel(a.id)
    _wait(mgr, a.id)
    mgr.create_from_uploads(_photos(), "c", "c")          # room again
    mgr.cancel(b.id)


def test_low_disk_refuses_new_jobs(make_manager):
    mgr, _ = make_manager()
    mgr.min_free_disk_gb = 10 ** 9                           # more than any disk has
    with pytest.raises(JobError, match="disk left"):
        mgr.create_from_uploads(_photos(), "s", "c")
    assert mgr.list() == []


def test_http_limit_is_a_clear_400(api):
    client, mgr = api
    mgr.min_free_disk_gb = 10 ** 9
    files = [("photos", (n, d.getvalue(), "image/jpeg")) for n, d in _photos()]
    r = client.post("/api/drone/jobs", files=files)
    assert r.status_code == 400 and "disk" in r.json()["detail"]
