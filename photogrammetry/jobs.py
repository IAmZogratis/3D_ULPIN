"""
Photogrammetry jobs: photos in, buildings out, in the background.

A job owns a folder under the runs directory:

    runs/<job_id>/job.json          state (persisted after every change)
    runs/<job_id>/images/           uploaded photos (or links to a sample dataset)
    runs/<job_id>/odm/              OpenDroneMap products
    runs/<job_id>/buildings.json    extracted buildings, floors, validation
    runs/<job_id>/buildings.geojson footprints

Lifecycle: CREATED -> UPLOADING -> QUEUED -> PROCESSING -> DOWNLOADING ->
EXTRACTING -> COMPLETED, or FAILED / CANCELED from any active state.

Jobs survive an API restart: a job that was waiting on NodeODM re-attaches to
the same ODM task; a job interrupted while uploading or extracting is resumed
from the last step whose output is on disk.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import time
import uuid as uuidlib

import requests
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, Callable, Dict, Iterable, List, Optional, Tuple

from photogrammetry.geometry.building_extraction import ExtractionParams
from photogrammetry.ingestion.odm_client import (IMAGE_EXTENSIONS, AUX_FILENAMES, ODMClient, ODMError,
                                                 TaskStatus, find_images)
from photogrammetry.pipeline import process_products, products_from_dir, survey_fingerprint
from photogrammetry.preflight import analyse as analyse_survey
from photogrammetry.profiles import PROFILE_ORDER, get_profile

log = logging.getLogger("photogrammetry.jobs")

ACTIVE = ("CREATED", "CHECKING", "UPLOADING", "QUEUED", "PROCESSING", "DOWNLOADING", "EXTRACTING")
FINAL = ("COMPLETED", "FAILED", "CANCELED")

MAX_FILE_BYTES = int(os.environ.get("ULPIN_MAX_PHOTO_MB", "80")) * 1024 * 1024
MAX_FILES = int(os.environ.get("ULPIN_MAX_PHOTOS", "2000"))
# Guards for a shared deployment: running jobs at once, and disk left for the OS.
MAX_ACTIVE_JOBS = int(os.environ.get("ULPIN_MAX_ACTIVE_JOBS", "3"))
MIN_FREE_DISK_GB = float(os.environ.get("ULPIN_MIN_FREE_DISK_GB", "5"))
MIN_IMAGES = 5
# Network errors that mean "try again", not "the reconstruction failed".
TRANSIENT_ERRORS = (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError)
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
_JOB_ID = re.compile(r"^[a-f0-9]{12}$")

# Overall progress bands: ODM's 0-100 % maps into PROCESSING's band.
_BANDS = {"CHECKING": (0, 1), "UPLOADING": (1, 8), "QUEUED": (8, 9), "PROCESSING": (9, 90), "DOWNLOADING": (90, 95),
          "EXTRACTING": (95, 99), "COMPLETED": (100, 100)}


class JobError(ValueError):
    """Bad request against a job (unknown id, wrong state, invalid upload)."""


class PreflightError(RuntimeError):
    """The photos cannot produce a usable reconstruction."""


@dataclass
class Job:
    id: str
    name: str
    city: str
    country_code: str
    profile: str
    status: str = "CREATED"
    progress: float = 0.0
    message: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    image_count: int = 0
    source: str = "upload"                # "upload" or "sample:<name>"
    survey_id: Optional[str] = None
    odm_uuid: Optional[str] = None
    odm_progress: float = 0.0
    odm_engine_version: Optional[str] = None
    odm_options: List[Dict[str, Any]] = field(default_factory=list)
    extraction: Dict[str, Any] = field(default_factory=dict)
    building_count: Optional[int] = None
    error: Optional[str] = None
    log_tail: List[str] = field(default_factory=list)
    preflight: Dict[str, Any] = field(default_factory=dict)
    failure: Dict[str, Any] = field(default_factory=dict)      # diagnosis of a FAILED job
    retry_of: Optional[str] = None
    published: bool = False
    started_at: Optional[float] = None
    finished_at: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["active"] = self.status in ACTIVE
        d["elapsed_s"] = round((self.finished_at or time.time()) - (self.started_at or self.created_at), 1)
        return d


def safe_filename(name: str) -> str:
    base = Path(name.replace("\\", "/")).name
    cleaned = _SAFE_NAME.sub("_", base).strip("._")
    if not cleaned:
        raise JobError(f"Invalid file name {name!r}")
    return cleaned


class JobManager:
    def __init__(self, root: str | Path, client_factory: Callable[[], ODMClient] = ODMClient,
                 samples_dir: Optional[str | Path] = None, poll_s: float = 5.0,
                 preflight: Callable[[Path], Dict[str, Any]] = analyse_survey):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.samples_dir = Path(samples_dir) if samples_dir else None
        self.client_factory = client_factory
        self.poll_s = poll_s
        self.preflight = preflight
        self.max_unreachable_s = float(os.environ.get("ULPIN_ODM_UNREACHABLE_S", "900"))
        self.max_active_jobs = MAX_ACTIVE_JOBS
        self.min_free_disk_gb = MIN_FREE_DISK_GB
        self._jobs: Dict[str, Job] = {}
        self._lock = threading.RLock()
        self._threads: Dict[str, threading.Thread] = {}
        self._cancel: Dict[str, threading.Event] = {}
        self._on_complete: List[Callable[[Job, Dict[str, Any]], None]] = []
        self._load()

    # ------------------------------------------------------------------ persistence
    def _dir(self, job_id: str) -> Path:
        if not _JOB_ID.match(job_id):
            raise JobError(f"Unknown job {job_id!r}")
        return self.root / job_id

    def _load(self) -> None:
        for path in sorted(self.root.glob("*/job.json")):
            try:
                data = json.loads(path.read_text())
                known = {f for f in Job.__dataclass_fields__}
                job = Job(**{k: v for k, v in data.items() if k in known})
                self._jobs[job.id] = job
            except (ValueError, TypeError) as exc:
                log.warning("skipping unreadable job file %s: %s", path, exc)

    def _save(self, job: Job) -> None:
        job.updated_at = time.time()
        path = self._dir(job.id) / "job.json"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(asdict(job), indent=2))
        tmp.replace(path)

    def _update(self, job: Job, **changes: Any) -> None:
        with self._lock:
            for k, v in changes.items():
                setattr(job, k, v)
            if "status" in changes and changes["status"] in _BANDS and "progress" not in changes:
                job.progress = float(_BANDS[changes["status"]][0])
            self._save(job)

    def on_complete(self, callback: Callable[[Job, Dict[str, Any]], None]) -> None:
        """Register a hook called with (job, result) when a job completes."""
        self._on_complete.append(callback)

    # ------------------------------------------------------------------ queries
    def list(self) -> List[Job]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)

    def get(self, job_id: str) -> Job:
        with self._lock:
            job = self._jobs.get(job_id)
        if not job:
            raise JobError(f"Unknown job {job_id!r}")
        return job

    def job_dir(self, job_id: str) -> Path:
        self.get(job_id)
        return self._dir(job_id)

    def result(self, job_id: str) -> Dict[str, Any]:
        path = self.job_dir(job_id) / "buildings.json"
        if not path.exists():
            raise JobError(f"Job {job_id} has no results yet")
        return json.loads(path.read_text())

    def list_samples(self) -> List[Dict[str, Any]]:
        if not self.samples_dir or not self.samples_dir.is_dir():
            return []
        out = []
        for d in sorted(p for p in self.samples_dir.iterdir() if p.is_dir()):
            img_dir = d / "images" if (d / "images").is_dir() else d
            images = [p for p in img_dir.iterdir() if p.suffix.lower() in IMAGE_EXTENSIONS]
            if len(images) >= MIN_IMAGES:
                out.append({"name": d.name, "image_count": len(images),
                            "size_mb": round(sum(p.stat().st_size for p in images) / 1e6, 1)})
        return out

    def sample_preflight(self, sample: str) -> Dict[str, Any]:
        """Preflight report for a server-side sample dataset (cached per process)."""
        if sample not in {s["name"] for s in self.list_samples()}:
            raise JobError(f"Unknown sample dataset {sample!r}")
        cache = self.__dict__.setdefault("_sample_reports", {})
        if sample not in cache:
            src = self.samples_dir / sample
            cache[sample] = self.preflight(src / "images" if (src / "images").is_dir() else src)
        return cache[sample]

    # ------------------------------------------------------------------ creation
    def _check_capacity(self) -> None:
        active = sum(1 for j in self.list() if j.status in ACTIVE)
        if active >= self.max_active_jobs:
            raise JobError(f"{active} jobs are already running (limit {self.max_active_jobs}); "
                           "wait for one to finish or cancel one")
        free_gb = shutil.disk_usage(self.root).free / 1024 ** 3
        if free_gb < self.min_free_disk_gb:
            raise JobError(f"Only {free_gb:.1f} GB of disk left for photogrammetry runs "
                           f"(need {self.min_free_disk_gb:.0f} GB free); delete old jobs first")

    def _new_job(self, name: str, city: str, country_code: str, profile: str,
                 extraction: Optional[Dict[str, Any]]) -> Job:
        prof = get_profile(profile)
        self._check_capacity()
        params = dict(prof.extraction)
        params.update({k: float(v) for k, v in (extraction or {}).items()
                       if k in ExtractionParams.__dataclass_fields__ and v is not None})
        job = Job(id=uuidlib.uuid4().hex[:12], name=name.strip()[:120] or "Drone survey",
                  city=(city or "survey").strip().lower()[:40], country_code=(country_code or "IN")[:2].upper(),
                  profile=prof.id, extraction=params)
        (self._dir(job.id) / "images").mkdir(parents=True)
        with self._lock:
            self._jobs[job.id] = job
            self._save(job)
        return job

    def create_from_uploads(self, files: Iterable[Tuple[str, BinaryIO]], name: str, city: str,
                            country_code: str = "IN", profile: Optional[str] = None,
                            extraction: Optional[Dict[str, Any]] = None) -> Job:
        job = self._new_job(name, city, country_code, profile, extraction)
        img_dir = self._dir(job.id) / "images"
        count = 0
        try:
            for filename, stream in files:
                fname = safe_filename(filename)
                if Path(fname).suffix.lower() not in IMAGE_EXTENSIONS and fname not in AUX_FILENAMES:
                    raise JobError(f"{filename}: not a supported photo type ({', '.join(sorted(IMAGE_EXTENSIONS))})")
                count += 1
                if count > MAX_FILES:
                    raise JobError(f"Too many files (limit {MAX_FILES})")
                target = img_dir / fname
                written = 0
                if count % 50 == 0 and shutil.disk_usage(self.root).free / 1024 ** 3 < self.min_free_disk_gb:
                    raise JobError("Disk space ran low during upload; delete old jobs and try again")
                with open(target, "wb") as fh:
                    while chunk := stream.read(1 << 20):
                        written += len(chunk)
                        if written > MAX_FILE_BYTES:
                            raise JobError(f"{filename} is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB")
                        fh.write(chunk)
            self._finish_creation(job)
        except Exception:
            self.delete(job.id, force=True)
            raise
        return job

    def create_from_sample(self, sample: str, name: Optional[str], city: str, country_code: str = "IN",
                           profile: Optional[str] = None, extraction: Optional[Dict[str, Any]] = None) -> Job:
        names = {s["name"] for s in self.list_samples()}
        if sample not in names:
            raise JobError(f"Unknown sample dataset {sample!r}")
        src = self.samples_dir / sample
        src = src / "images" if (src / "images").is_dir() else src
        job = self._new_job(name or f"Sample: {sample}", city, country_code, profile, extraction)
        img_dir = self._dir(job.id) / "images"
        for p in src.iterdir():
            if p.suffix.lower() in IMAGE_EXTENSIONS or p.name in AUX_FILENAMES:
                (img_dir / p.name).symlink_to(p.resolve())
        job.source = f"sample:{sample}"
        self._finish_creation(job)
        return job

    def _finish_creation(self, job: Job) -> None:
        images = [p for p in find_images(self._dir(job.id) / "images") if p.suffix.lower() in IMAGE_EXTENSIONS]
        if len(images) < MIN_IMAGES:
            raise JobError(f"Need at least {MIN_IMAGES} overlapping photos, got {len(images)}")
        self._update(job, image_count=len(images), survey_id=survey_fingerprint(images),
                     message=f"{len(images)} photos ready")

    # ------------------------------------------------------------------ running
    def start(self, job_id: str) -> Job:
        job = self.get(job_id)
        with self._lock:
            if job_id in self._threads and self._threads[job_id].is_alive():
                raise JobError(f"Job {job_id} is already running")
            if job.status != "CREATED":
                raise JobError(f"Job {job_id} is {job.status}; only new jobs can be started")
            self._spawn(job)
        return job

    def _spawn(self, job: Job) -> None:
        ev = threading.Event()
        self._cancel[job.id] = ev
        t = threading.Thread(target=self._run, args=(job, ev), name=f"job-{job.id}", daemon=True)
        self._threads[job.id] = t
        t.start()

    def resume_incomplete(self) -> List[str]:
        """Restart jobs that an API restart interrupted. Returns their ids."""
        resumed = []
        for job in self.list():
            if job.status in ACTIVE and job.status != "CREATED":
                log.info("resuming job %s from %s", job.id, job.status)
                self._spawn(job)
                resumed.append(job.id)
        return resumed

    def cancel(self, job_id: str) -> Job:
        job = self.get(job_id)
        if job.status not in ACTIVE:
            raise JobError(f"Job {job_id} is {job.status}")
        ev = self._cancel.get(job_id)
        if ev:
            ev.set()
        if job.odm_uuid:
            try:
                self.client_factory().cancel(job.odm_uuid)
            except (ODMError, OSError) as exc:
                log.warning("could not cancel ODM task %s: %s", job.odm_uuid, exc)
        if not (job_id in self._threads and self._threads[job_id].is_alive()):
            self._update(job, status="CANCELED", message="Canceled", finished_at=time.time())
        return job

    def delete(self, job_id: str, force: bool = False) -> None:
        job = self.get(job_id)
        if job.status in ACTIVE and job.status != "CREATED" and not force:
            raise JobError(f"Job {job_id} is {job.status}; cancel it first")
        if job.odm_uuid:
            try:
                self.client_factory().remove(job.odm_uuid)
            except (ODMError, OSError):
                pass
        with self._lock:
            self._jobs.pop(job_id, None)
        shutil.rmtree(self._dir(job_id), ignore_errors=True)

    def overlays(self, job_id: str) -> Dict[str, Any]:
        """Overlay metadata; built on demand for jobs finished before overlays existed."""
        result = self.result(job_id)
        if "overlays" not in result:
            from photogrammetry.overlays import build_overlays
            jdir = self._dir(job_id)
            result["overlays"] = build_overlays(products_from_dir(jdir / "odm"), jdir, result)
            tmp = jdir / "buildings.json.tmp"
            tmp.write_text(json.dumps(result, indent=2))
            tmp.replace(jdir / "buildings.json")
        return result["overlays"]

    def retry(self, job_id: str, profile: Optional[str] = None) -> Job:
        """New job on the same photos, by default one profile lighter after running out of memory.

        Uploaded photos are hard-linked (no extra disk, and the retry survives deleting the
        original job); sample photos are linked to the dataset again.
        """
        old = self.get(job_id)
        if old.status not in FINAL:
            raise JobError(f"Job {job_id} is {old.status}; only finished jobs can be retried")
        target = profile or old.failure.get("suggested_profile") or old.profile
        get_profile(target)                                   # KeyError for unknown ids
        job = self._new_job(f"{old.name} (retry, {target})", old.city, old.country_code, target, old.extraction)
        src_dir, dst_dir = self._dir(old.id) / "images", self._dir(job.id) / "images"
        try:
            for p in src_dir.iterdir():
                real = p.resolve()
                if p.is_symlink():
                    (dst_dir / p.name).symlink_to(real)
                else:
                    try:
                        os.link(real, dst_dir / p.name)
                    except OSError:                           # different filesystem
                        shutil.copy2(real, dst_dir / p.name)
            job.source = old.source
            job.retry_of = old.id
            self._finish_creation(job)
        except Exception:
            self.delete(job.id, force=True)
            raise
        self.start(job.id)
        return job

    def mark_published(self, job_id: str) -> Job:
        job = self.get(job_id)
        self._update(job, published=True)
        return job

    def reextract(self, job_id: str, extraction: Dict[str, Any]) -> Dict[str, Any]:
        """Re-run building extraction with new parameters on finished ODM products."""
        job = self.get(job_id)
        if job.status != "COMPLETED":
            raise JobError(f"Job {job_id} is {job.status}; extraction needs a completed job")
        params = dict(job.extraction)
        params.update({k: float(v) for k, v in extraction.items()
                       if k in ExtractionParams.__dataclass_fields__ and v is not None})
        result = self._extract(job, params)
        self._update(job, extraction=params, building_count=len(result["buildings"]),
                     message=f"Re-extracted: {len(result['buildings'])} buildings")
        for cb in self._on_complete:
            cb(job, result)
        return result

    def _extract(self, job: Job, params: Dict[str, Any]) -> Dict[str, Any]:
        jdir = self._dir(job.id)
        products = products_from_dir(jdir / "odm")
        return process_products(
            products, jdir, job.survey_id or job.id.upper(), job.city, job.country_code,
            ExtractionParams(**params),
            odm_meta={"uuid": job.odm_uuid, "engine_version": job.odm_engine_version, "profile": job.profile})

    def _run(self, job: Job, cancel: threading.Event) -> None:
        jdir = self._dir(job.id)
        client = self.client_factory()
        try:
            if job.started_at is None:
                self._update(job, started_at=time.time())

            # 0. preflight: stop bad surveys before they cost an hour of processing
            if not job.odm_uuid and not job.preflight:
                self._update(job, status="CHECKING", message="Checking photos (GPS, camera, overlap)")
                report = self.preflight(jdir / "images")
                self._update(job, preflight=report)
                if not report["ok"]:
                    raise PreflightError("Photos failed the preflight check: " + " ".join(report["errors"]))

            # 1. upload (skipped when resuming a job that already has an ODM task)
            if not job.odm_uuid:
                health = client.check_health()
                if not health["online"]:
                    raise ODMError(f"NodeODM worker is offline: {health.get('error')}")
                job.odm_engine_version = health["info"].get("engineVersion")
                profile = get_profile(job.profile)
                options = profile.options_list()
                self._update(job, status="UPLOADING", message="Uploading photos", odm_options=options)
                files = find_images(jdir / "images")

                def uploaded(done: int, total: int) -> None:
                    lo, hi = _BANDS["UPLOADING"]
                    self._update(job, progress=lo + (hi - lo) * done / total,
                                 message=f"Uploaded {done}/{total} photos")
                    if cancel.is_set():
                        raise ODMError("canceled during upload")

                uuid = client.create_task(files, options=options, name=f"{job.name} [{job.id}]",
                                          on_upload=uploaded)
                self._update(job, odm_uuid=uuid, status="QUEUED", message="Waiting for the ODM worker")

            # 2. wait for ODM
            if job.status in ("QUEUED", "PROCESSING", "UPLOADING"):
                self._wait_odm(job, client, cancel)

            # 3. download products
            if job.status == "DOWNLOADING" or not (jdir / "odm" / "odm_dem" / "dsm.tif").exists():
                self._update(job, status="DOWNLOADING", message="Downloading orthophoto, DSM, DTM, mesh")
                for attempt in range(3):
                    try:
                        client.download_products(job.odm_uuid, jdir / "odm")
                        break
                    except TRANSIENT_ERRORS:
                        if attempt == 2:
                            raise
                        cancel.wait(self.poll_s * (attempt + 1))

            # 4. extract buildings
            self._update(job, status="EXTRACTING", message="Finding buildings")
            result = self._extract(job, job.extraction)
            self._update(job, status="COMPLETED", progress=100.0, building_count=len(result["buildings"]),
                         message=f"{len(result['buildings'])} buildings found", finished_at=time.time())
            for cb in self._on_complete:
                try:
                    cb(job, result)
                except Exception as exc:  # noqa: BLE001 - a hook must not fail the job
                    log.exception("on_complete hook failed for %s: %s", job.id, exc)
        except Exception as exc:  # noqa: BLE001 - every failure is recorded on the job
            if cancel.is_set():
                self._update(job, status="CANCELED", message="Canceled", finished_at=time.time())
            else:
                log.exception("job %s failed", job.id)
                self._update(job, status="FAILED", error=str(exc)[:4000], message="Failed",
                             failure=diagnose_failure(str(exc), job.profile),
                             finished_at=time.time())

    def _wait_odm(self, job: Job, client: ODMClient, cancel: threading.Event) -> None:
        """Poll the ODM task. A busy worker can drop a request; that is not a failure of an
        hour-long reconstruction, so connection errors are retried with backoff until the
        worker has been unreachable for `max_unreachable_s`."""
        log_line = 0
        unreachable_since: Optional[float] = None
        misses = 0
        while True:
            if cancel.is_set():
                raise ODMError("canceled")
            try:
                info = client.task_info(job.odm_uuid)
            except TRANSIENT_ERRORS as exc:
                unreachable_since = unreachable_since or time.monotonic()
                down = time.monotonic() - unreachable_since
                if down > self.max_unreachable_s:
                    raise ODMError(f"NodeODM worker not reachable for {down:.0f}s: {exc}") from exc
                misses += 1
                self._update(job, message=f"Worker not answering ({type(exc).__name__}); retrying")
                cancel.wait(min(60.0, self.poll_s * 2 ** min(misses, 5)))
                continue
            unreachable_since, misses = None, 0
            try:
                new_lines = client.task_output(job.odm_uuid, line=log_line)
                log_line += len(new_lines)
                tail = (job.log_tail + [ln[:300] for ln in new_lines])[-40:]
            except (ODMError, *TRANSIENT_ERRORS):
                tail = job.log_tail
            if info.status_code == TaskStatus.COMPLETED:
                self._update(job, status="DOWNLOADING", odm_progress=100.0, log_tail=tail,
                             message="Reconstruction finished")
                return
            if info.status_code in (TaskStatus.FAILED, TaskStatus.CANCELED):
                raise ODMError(f"ODM task {info.status}: {info.error or ''} {' | '.join(tail[-5:])}")
            lo, hi = _BANDS["PROCESSING"]
            status = "PROCESSING" if info.status_code == TaskStatus.RUNNING else "QUEUED"
            self._update(job, status=status, odm_progress=info.progress, log_tail=tail,
                         progress=lo + (hi - lo) * info.progress / 100.0 if status == "PROCESSING" else job.progress,
                         message=_stage_message(tail, info.progress))
            cancel.wait(self.poll_s)


def _lighter(profile: str) -> Optional[str]:
    order = PROFILE_ORDER
    i = order.index(profile) if profile in order else 1
    return order[i - 1] if i > 0 else None


def diagnose_failure(error: str, profile: str) -> Dict[str, Any]:
    """Turn a failure into something a user can act on."""
    text = error.lower()
    if any(k in text for k in ("not enough memory", "out of memory", "child returned 137", "killed")):
        lighter = _lighter(profile)
        if lighter:
            msg = (f"The worker ran out of memory on the {profile} profile. Retry with {lighter}, close other "
                   "programs, or use a worker with more RAM.")
        else:
            msg = ("The worker ran out of memory even on the lite profile. Use fewer photos per job, close other "
                   "programs, or a worker with more RAM.")
        return {"kind": "out_of_memory", "message": msg, "suggested_profile": lighter}
    if "offline" in text or "connection refused" in text or "not reachable" in text:
        return {"kind": "worker_offline", "suggested_profile": None,
                "message": "The NodeODM worker was not reachable. Start it (docker compose up -d nodeodm) and retry."}
    if "preflight" in text:
        return {"kind": "preflight", "suggested_profile": None,
                "message": "The photos failed the photo check; see the report below. Fix the photos and upload again."}
    if any(k in text for k in ("not enough features", "no reconstruction", "reconstruction failed",
                               "could not find", "not enough images")):
        return {"kind": "reconstruction", "suggested_profile": None,
                "message": "OpenDroneMap could not match the photos. Check overlap (70–80 %), blur and that the "
                           "photos show the same area."}
    return {"kind": "other", "suggested_profile": None, "message": "Processing failed; see the error and the log."}


_STAGES = [
    ("opensfm", "Matching photos (structure from motion)"),
    ("DensifyPointCloud", "Building dense point cloud"),
    ("odm_filterpoints", "Filtering point cloud"),
    ("odm_meshing", "Meshing"),
    ("mvs_texturing", "Texturing mesh"),
    ("odm_georeferencing", "Georeferencing"),
    ("odm_dem", "Computing DSM / DTM"),
    ("odm_orthophoto", "Rendering orthophoto"),
    ("3d_tiles", "Building 3D Tiles"),
]


def _stage_message(tail: List[str], progress: float) -> str:
    for line in reversed(tail):
        for key, label in _STAGES:
            if key in line:
                return f"{label} (ODM {progress:.0f}%)"
    return f"Reconstructing (ODM {progress:.0f}%)"
