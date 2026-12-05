"""
Real photogrammetry over HTTP: hardware check, processing profiles, jobs.

    GET    /api/drone/profiles                 profiles and what each produces
    GET    /api/drone/hardware?images=&megapixels=   worker + local hardware, recommended profile
    GET    /api/drone/samples                  sample datasets available on the server
    GET    /api/drone/jobs                     all jobs, newest first
    POST   /api/drone/jobs                     multipart upload of photos -> new job (starts it)
    POST   /api/drone/jobs/from-sample         start a job on a server-side sample dataset
    GET    /api/drone/jobs/{id}                status, progress, ODM log tail
    POST   /api/drone/jobs/{id}/cancel
    DELETE /api/drone/jobs/{id}
    GET    /api/drone/jobs/{id}/result         buildings.json
    GET    /api/drone/jobs/{id}/buildings.geojson
    POST   /api/drone/jobs/{id}/extract        re-run building extraction with new thresholds
    POST   /api/drone/jobs/{id}/publish        add the buildings to the city's building list
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from photogrammetry.api.publish import publish_result
from photogrammetry.ingestion.odm_client import ODMClient
from photogrammetry.jobs import JobError, JobManager
from photogrammetry.profiles import (DEFAULT_PROFILE, PROFILE_ORDER, PROFILES, detect_local_hardware,
                                     recommend_profile, worker_hardware)

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNS_DIR = Path(os.environ.get("ULPIN_RUNS_DIR", REPO_ROOT / "runs"))
SAMPLES_DIR = os.environ.get("ULPIN_SAMPLE_DATASETS")

router = APIRouter(prefix="/api/drone", tags=["Photogrammetry jobs"])

_manager: Optional[JobManager] = None


def get_manager() -> JobManager:
    global _manager
    if _manager is None:
        _manager = JobManager(RUNS_DIR, samples_dir=SAMPLES_DIR)
    return _manager


def set_manager(manager: JobManager) -> None:
    """Swap the manager (tests, or an app that configures its own)."""
    global _manager
    _manager = manager


def startup() -> Dict[str, Any]:
    """Resume interrupted jobs and re-publish published ones (the building list is in memory)."""
    mgr = get_manager()
    resumed = mgr.resume_incomplete()
    republished = 0
    for job in mgr.list():
        if job.published and job.status == "COMPLETED":
            try:
                republished += publish_result(job, mgr.result(job.id))
            except JobError:
                pass
    mgr.on_complete(lambda job, result: publish_result(job, result) if job.published else None)
    return {"resumed": resumed, "republished_buildings": republished}


def _bad(exc: JobError) -> HTTPException:
    msg = str(exc)
    return HTTPException(status_code=404 if msg.startswith("Unknown job") else 400, detail=msg)


class ExtractionOverrides(BaseModel):
    min_height_m: Optional[float] = Field(None, ge=0.5, le=50)
    min_area_m2: Optional[float] = Field(None, ge=1, le=100000)
    vegetation_exg: Optional[float] = Field(None, ge=-1, le=1)
    roughness_m: Optional[float] = Field(None, ge=0.05, le=10)
    simplify_m: Optional[float] = Field(None, ge=0, le=10)


class SampleJobRequest(BaseModel):
    sample: str
    name: Optional[str] = None
    city: str = "survey"
    country_code: str = Field("IN", min_length=2, max_length=2)
    profile: str = DEFAULT_PROFILE
    extraction: Optional[ExtractionOverrides] = None


@router.get("/profiles")
def list_profiles() -> Dict[str, Any]:
    return {"default": DEFAULT_PROFILE, "order": PROFILE_ORDER,
            "profiles": [PROFILES[p].to_dict() for p in PROFILE_ORDER]}


@router.get("/hardware")
def hardware(images: int = Query(100, ge=1, le=100000),
             megapixels: float = Query(12.0, gt=0, le=200)) -> Dict[str, Any]:
    """Worker capacity and the best profile for a survey of `images` photos."""
    health = ODMClient().check_health()
    worker = worker_hardware(health.get("info")) if health["online"] else {}
    local = detect_local_hardware()
    # Size against the worker when it is reachable; otherwise against this machine.
    basis = worker if worker.get("total_memory_gb") else local
    rec = recommend_profile(images, basis.get("total_memory_gb", 0.0), basis.get("cpu_cores", 1),
                            megapixels, has_gpu=local.get("cuda_capable", False),
                            available_memory_gb=basis.get("available_memory_gb"))
    return {
        "worker_online": health["online"],
        "worker": worker,
        "worker_error": None if health["online"] else health.get("error"),
        "local": local,
        "sized_against": "worker" if basis is worker else "local",
        "recommendation": rec,
    }


@router.get("/crs/convert")
def convert_crs(lat: float = Query(..., ge=-80, le=84), lon: float = Query(..., ge=-180, le=180),
                epsg: Optional[int] = Query(None, description="Target EPSG code; default: the point's UTM zone")
                ) -> Dict[str, Any]:
    """WGS84 lat/lon -> projected coordinates (pyproj, exact)."""
    from pyproj import CRS, Transformer
    from pyproj.exceptions import CRSError
    if epsg is None:
        zone = int((lon + 180) // 6) + 1
        epsg = (32600 if lat >= 0 else 32700) + zone
    try:
        target = CRS.from_epsg(epsg)
    except CRSError:
        raise HTTPException(400, f"Unknown EPSG code {epsg}")
    if not target.is_projected:
        raise HTTPException(400, f"EPSG:{epsg} is not a projected CRS")
    x, y = Transformer.from_crs("EPSG:4326", target, always_xy=True).transform(lon, lat)
    return {"lat": lat, "lon": lon, "epsg": epsg, "name": target.name,
            "easting": round(x, 3), "northing": round(y, 3), "units": target.axis_info[0].unit_name}


@router.get("/samples")
def samples() -> List[Dict[str, Any]]:
    return get_manager().list_samples()


@router.get("/samples/{sample}/preflight")
def sample_preflight(sample: str) -> Dict[str, Any]:
    """GPS, camera, flight height, GSD and overlap check of a sample dataset."""
    try:
        return get_manager().sample_preflight(sample)
    except JobError as exc:
        raise _bad(exc)


@router.get("/jobs")
def list_jobs() -> List[Dict[str, Any]]:
    return [j.to_dict() for j in get_manager().list()]


@router.post("/jobs", status_code=201)
def create_job(
    photos: List[UploadFile] = File(..., description="Overlapping geotagged drone photos"),
    name: str = Form("Drone survey"),
    city: str = Form("survey"),
    country_code: str = Form("IN"),
    profile: str = Form(DEFAULT_PROFILE),
    min_height_m: Optional[float] = Form(None),
    min_area_m2: Optional[float] = Form(None),
) -> Dict[str, Any]:
    mgr = get_manager()
    extraction = ExtractionOverrides(min_height_m=min_height_m, min_area_m2=min_area_m2).model_dump()
    try:
        job = mgr.create_from_uploads(((f.filename or "photo.jpg", f.file) for f in photos), name, city,
                                      country_code, profile, extraction)
        mgr.start(job.id)
    except KeyError as exc:
        raise HTTPException(400, str(exc).strip("'\""))
    except JobError as exc:
        raise _bad(exc)
    return job.to_dict()


@router.post("/jobs/from-sample", status_code=201)
def create_sample_job(req: SampleJobRequest) -> Dict[str, Any]:
    mgr = get_manager()
    try:
        job = mgr.create_from_sample(req.sample, req.name, req.city, req.country_code, req.profile,
                                     req.extraction.model_dump() if req.extraction else None)
        mgr.start(job.id)
    except KeyError as exc:
        raise HTTPException(400, str(exc).strip("'\""))
    except JobError as exc:
        raise _bad(exc)
    return job.to_dict()


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> Dict[str, Any]:
    try:
        return get_manager().get(job_id).to_dict()
    except JobError as exc:
        raise _bad(exc)


class RetryRequest(BaseModel):
    profile: Optional[str] = None


@router.post("/jobs/{job_id}/retry", status_code=201)
def retry_job(job_id: str, req: RetryRequest) -> Dict[str, Any]:
    """Run the same photos again; defaults to one profile lighter after running out of memory."""
    try:
        return get_manager().retry(job_id, req.profile).to_dict()
    except KeyError as exc:
        raise HTTPException(400, str(exc).strip("'\""))
    except JobError as exc:
        raise _bad(exc)


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> Dict[str, Any]:
    try:
        return get_manager().cancel(job_id).to_dict()
    except JobError as exc:
        raise _bad(exc)


@router.delete("/jobs/{job_id}", status_code=204)
def delete_job(job_id: str) -> None:
    try:
        get_manager().delete(job_id)
    except JobError as exc:
        raise _bad(exc)


@router.get("/jobs/{job_id}/result")
def job_result(job_id: str) -> Dict[str, Any]:
    try:
        return get_manager().result(job_id)
    except JobError as exc:
        raise _bad(exc)


@router.get("/jobs/{job_id}/buildings.geojson")
def job_geojson(job_id: str):
    try:
        path = get_manager().job_dir(job_id) / "buildings.geojson"
    except JobError as exc:
        raise _bad(exc)
    if not path.exists():
        raise HTTPException(404, "No results yet")
    return FileResponse(path, media_type="application/geo+json", filename=f"{job_id}-buildings.geojson")


@router.get("/jobs/{job_id}/overlays")
def job_overlays(job_id: str) -> Dict[str, Any]:
    """Orthophoto bounds, 3D Tiles path, survey centre and ground elevation."""
    try:
        return get_manager().overlays(job_id)
    except JobError as exc:
        raise _bad(exc)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))


@router.get("/jobs/{job_id}/overlays/orthophoto.png")
def job_orthophoto(job_id: str):
    try:
        mgr = get_manager()
        mgr.overlays(job_id)
        path = mgr.job_dir(job_id) / "overlays" / "orthophoto.png"
    except JobError as exc:
        raise _bad(exc)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    if not path.exists():
        raise HTTPException(404, "This survey has no orthophoto")
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


_TILE_TYPES = {".json": "application/json", ".b3dm": "application/octet-stream", ".pnts": "application/octet-stream",
               ".glb": "model/gltf-binary", ".i3dm": "application/octet-stream", ".cmpt": "application/octet-stream",
               ".subtree": "application/octet-stream"}


@router.get("/jobs/{job_id}/tiles/{tile_path:path}")
def job_tiles(job_id: str, tile_path: str):
    """Serve the survey's OGC 3D Tiles (files under odm/3d_tiles only)."""
    try:
        root = (get_manager().job_dir(job_id) / "odm" / "3d_tiles").resolve()
    except JobError as exc:
        raise _bad(exc)
    target = (root / tile_path).resolve()
    if root not in target.parents or not target.is_file() or target.suffix.lower() not in _TILE_TYPES:
        raise HTTPException(404, "No such tile")
    return FileResponse(target, media_type=_TILE_TYPES[target.suffix.lower()],
                        headers={"Cache-Control": "public, max-age=3600"})


@router.post("/jobs/{job_id}/extract")
def reextract(job_id: str, overrides: ExtractionOverrides) -> Dict[str, Any]:
    try:
        return get_manager().reextract(job_id, overrides.model_dump())
    except JobError as exc:
        raise _bad(exc)


@router.post("/jobs/{job_id}/publish")
def publish(job_id: str) -> Dict[str, Any]:
    """Add the job's buildings to the in-memory building list for its city, so
    /api/buildings and the 3D viewer show them. Re-publishing replaces them."""
    mgr = get_manager()
    try:
        job = mgr.get(job_id)
        result = mgr.result(job_id)
    except JobError as exc:
        raise _bad(exc)
    count = publish_result(job, result)
    mgr.mark_published(job_id)
    return {"published": count, "city": job.city}
