"""
NodeODM REST client.

Talks to a real NodeODM worker (https://github.com/OpenDroneMap/NodeODM) to run
Structure-from-Motion + Multi-View Stereo on a set of drone photos and fetch the
products: orthophoto, DSM, DTM, point cloud, textured mesh.

Start a worker locally with:

    docker run -d --name nodeodm -p 3000:3000 opendronemap/nodeodm

The API used here (init -> upload in batches -> commit -> poll -> download) avoids
building one huge multipart body, so surveys with hundreds of photos are fine.
"""
from __future__ import annotations

import json
import logging
import os
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import requests

logger = logging.getLogger("odm_client")

DEFAULT_NODEODM_URL = os.environ.get("NODEODM_URL", "http://localhost:3000")
DEFAULT_NODEODM_TOKEN = os.environ.get("NODEODM_TOKEN", "")

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".tif", ".tiff", ".png", ".dng"}
# Auxiliary files NodeODM accepts alongside the photos.
AUX_FILENAMES = {"gcp_list.txt", "geo.txt", "image_groups.txt", "align.laz", "align.las", "align.tif"}


class TaskStatus:
    QUEUED = 10
    RUNNING = 20
    FAILED = 30
    COMPLETED = 40
    CANCELED = 50

    NAMES = {10: "QUEUED", 20: "RUNNING", 30: "FAILED", 40: "COMPLETED", 50: "CANCELED"}

    @classmethod
    def name(cls, code: Optional[int]) -> str:
        return cls.NAMES.get(code or 0, "UNKNOWN")


class ODMError(RuntimeError):
    pass


@dataclass
class TaskInfo:
    uuid: str
    status_code: int
    progress: float
    images_count: int
    processing_time_ms: int
    error: Optional[str]
    raw: Dict[str, Any]

    @property
    def status(self) -> str:
        return TaskStatus.name(self.status_code)

    @property
    def finished(self) -> bool:
        return self.status_code in (TaskStatus.FAILED, TaskStatus.COMPLETED, TaskStatus.CANCELED)


# Where each product lives inside NodeODM's all.zip (the only downloadable asset).
PRODUCT_PATHS = {
    "orthophoto": "odm_orthophoto/odm_orthophoto.tif",
    "dsm": "odm_dem/dsm.tif",
    "dtm": "odm_dem/dtm.tif",
    "point_cloud": "odm_georeferencing/odm_georeferenced_model.laz",
    "textured_model": "odm_texturing/odm_textured_model_geo.obj",
    "tileset": "3d_tiles/model/tileset.json",
    "shots": "odm_report/shots.geojson",
    "report": "odm_report/report.pdf",
}
REQUIRED_PRODUCTS = ("orthophoto", "dsm", "dtm")


def find_images(folder: str | Path) -> List[Path]:
    """Photos (and recognised auxiliary files) in a folder, sorted by name."""
    folder = Path(folder)
    files = [p for p in sorted(folder.iterdir()) if p.is_file()]
    return [p for p in files if p.suffix.lower() in IMAGE_EXTENSIONS or p.name in AUX_FILENAMES]


def _session_with_get_retries() -> requests.Session:
    """NodeODM (Node.js) closes idle keep-alive connections after ~5 s. Polling at
    about that interval hits connections the server has just closed and fails with
    RemoteDisconnected (measured: 4 of 16 polls at 5 s). Idempotent GETs are retried
    on a fresh connection; POSTs (uploads, commits) never are."""
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry
    retry = Retry(total=3, connect=3, read=3, status=0, backoff_factor=0.2,
                  allowed_methods=frozenset({"GET"}), raise_on_status=False)
    session = requests.Session()
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


class ODMClient:
    def __init__(self, base_url: str = DEFAULT_NODEODM_URL, token: str = DEFAULT_NODEODM_TOKEN,
                 timeout_s: float = 30.0, session: Optional[requests.Session] = None):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout_s = timeout_s
        self.http = session or _session_with_get_retries()

    # ------------------------------------------------------------------ helpers
    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def _params(self, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        params = dict(extra or {})
        if self.token:
            params["token"] = self.token
        return params

    def _json(self, resp: requests.Response) -> Any:
        try:
            data = resp.json()
        except ValueError as exc:
            raise ODMError(f"NodeODM returned non-JSON ({resp.status_code}): {resp.text[:200]}") from exc
        if resp.status_code >= 400 or (isinstance(data, dict) and data.get("error")):
            raise ODMError(f"NodeODM error ({resp.status_code}): {data.get('error') if isinstance(data, dict) else data}")
        return data

    # ------------------------------------------------------------------ node
    def check_health(self) -> Dict[str, Any]:
        """Is the worker reachable? Returns its /info payload when it is."""
        try:
            resp = self.http.get(self._url("/info"), params=self._params(), timeout=3)
            return {"online": True, "info": self._json(resp)}
        except Exception as exc:  # noqa: BLE001 - health check reports any failure
            return {"online": False, "error": str(exc), "message": f"NodeODM not reachable at {self.base_url}"}

    def available_options(self) -> List[Dict[str, Any]]:
        resp = self.http.get(self._url("/options"), params=self._params(), timeout=self.timeout_s)
        return self._json(resp)

    # ------------------------------------------------------------------ options
    @staticmethod
    def build_task_options(
        orthophoto_resolution_cm: float = 5.0,
        dsm_resolution_cm: float = 10.0,
        generate_dsm: bool = True,
        generate_dtm: bool = True,
        generate_3d_tiles: bool = False,
        generate_point_cloud: bool = True,
        feature_quality: str = "medium",
        pc_quality: str = "medium",
        fast: bool = False,
        extra: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """ODM options in NodeODM's [{name, value}] form.

        DSM + DTM are required by the building extractor (height = DSM - DTM).
        `fast` trades accuracy for speed: good for demos on a laptop.
        """
        opts: Dict[str, Any] = {
            "orthophoto-resolution": orthophoto_resolution_cm,
            "dem-resolution": dsm_resolution_cm,
            "dsm": generate_dsm,
            "dtm": generate_dtm,
            "pc-las": generate_point_cloud,
            "feature-quality": feature_quality,
            "pc-quality": pc_quality,
            "auto-boundary": True,
        }
        if generate_3d_tiles:
            opts["3d-tiles"] = True
        if fast:
            opts.update({"feature-quality": "low", "pc-quality": "low", "mesh-octree-depth": 10,
                         "skip-report": True})
        if extra:
            opts.update(extra)
        return [{"name": k, "value": v} for k, v in opts.items()]

    def create_task_payload(self, survey_name: str, options: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        return {"name": survey_name, "options": options or self.build_task_options()}

    # ------------------------------------------------------------------ task lifecycle
    def create_task(
        self,
        files: Sequence[str | Path],
        options: Optional[List[Dict[str, Any]]] = None,
        name: str = "3D-ULPIN survey",
        batch_size: int = 10,
        on_upload: Optional[Callable[[int, int], None]] = None,
    ) -> str:
        """Upload photos and start processing. Returns the task UUID."""
        files = [Path(f) for f in files]
        if not files:
            raise ODMError("No images to upload")
        n_images = sum(1 for f in files if f.suffix.lower() in IMAGE_EXTENSIONS)
        if n_images < 2:
            raise ODMError(f"Photogrammetry needs at least 2 overlapping photos, got {n_images}")

        payload = self.create_task_payload(name, options)
        # NodeODM parses /task/new/init with multer, which reads multipart/form-data
        # only: a urlencoded body is silently ignored and the task runs with defaults
        # (no DSM/DTM). Send the fields as multipart parts.
        resp = self.http.post(
            self._url("/task/new/init"),
            params=self._params(),
            files={"name": (None, payload["name"]), "options": (None, json.dumps(payload["options"]))},
            timeout=self.timeout_s,
        )
        uuid = self._json(resp)["uuid"]
        logger.info("NodeODM task %s created, uploading %d files", uuid, len(files))

        sent = 0
        for start in range(0, len(files), batch_size):
            batch = files[start:start + batch_size]
            handles = [open(f, "rb") for f in batch]
            try:
                multipart = [("images", (f.name, h)) for f, h in zip(batch, handles)]
                resp = self.http.post(self._url(f"/task/new/upload/{uuid}"), params=self._params(),
                                      files=multipart, timeout=max(self.timeout_s, 300))
                self._json(resp)
            finally:
                for h in handles:
                    h.close()
            sent += len(batch)
            if on_upload:
                on_upload(sent, len(files))

        resp = self.http.post(self._url(f"/task/new/commit/{uuid}"), params=self._params(), timeout=self.timeout_s)
        self._json(resp)
        return uuid

    def task_info(self, uuid: str) -> TaskInfo:
        resp = self.http.get(self._url(f"/task/{uuid}/info"), params=self._params(), timeout=self.timeout_s)
        data = self._json(resp)
        status = data.get("status") or {}
        return TaskInfo(
            uuid=uuid,
            status_code=int(status.get("code") or 0),
            progress=float(data.get("progress") or 0.0),
            images_count=int(data.get("imagesCount") or 0),
            processing_time_ms=int(data.get("processingTime") or 0),
            error=status.get("errorMessage"),
            raw=data,
        )

    def task_output(self, uuid: str, line: int = 0) -> List[str]:
        """Console log lines of the task from `line` on."""
        resp = self.http.get(self._url(f"/task/{uuid}/output"), params=self._params({"line": line}),
                             timeout=self.timeout_s)
        return self._json(resp)

    def wait_for_completion(
        self,
        uuid: str,
        poll_s: float = 5.0,
        timeout_s: Optional[float] = None,
        on_progress: Optional[Callable[[TaskInfo], None]] = None,
    ) -> TaskInfo:
        started = time.monotonic()
        while True:
            info = self.task_info(uuid)
            if on_progress:
                on_progress(info)
            if info.finished:
                if info.status_code != TaskStatus.COMPLETED:
                    tail = "\n".join(self.task_output(uuid)[-25:])
                    raise ODMError(f"Task {uuid} {info.status}: {info.error or ''}\n{tail}")
                return info
            if timeout_s and time.monotonic() - started > timeout_s:
                raise ODMError(f"Task {uuid} still {info.status} after {timeout_s:.0f}s")
            time.sleep(poll_s)

    def download_asset(self, uuid: str, asset: str, dest_dir: str | Path) -> Path:
        dest_dir = Path(dest_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        target = dest_dir / asset
        with self.http.get(self._url(f"/task/{uuid}/download/{asset}"), params=self._params(),
                           stream=True, timeout=max(self.timeout_s, 300)) as resp:
            # NodeODM reports a missing asset as a JSON {"error": ...} body.
            if resp.status_code != 200 or "application/json" in resp.headers.get("content-type", ""):
                raise ODMError(f"Asset {asset} unavailable for task {uuid}: {resp.status_code} {resp.text[:200]}")
            tmp = target.with_suffix(target.suffix + ".part")
            with open(tmp, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=1 << 20):
                    fh.write(chunk)
            tmp.replace(target)
        return target

    def download_products(self, uuid: str, dest_dir: str | Path) -> Dict[str, Path]:
        """Download all.zip, unpack it into dest_dir and locate each product.

        Raises ODMError if the orthophoto, DSM or DTM is missing: the building
        extractor cannot work without them.
        """
        dest_dir = Path(dest_dir)
        archive = self.download_asset(uuid, "all.zip", dest_dir)
        root = dest_dir.resolve()
        with zipfile.ZipFile(archive) as zf:
            for member in zf.infolist():
                target = (root / member.filename).resolve()
                if root not in target.parents and target != root:
                    raise ODMError(f"Refusing to unpack {member.filename!r} outside {root}")
            zf.extractall(root)
        archive.unlink()

        products = {key: root / rel for key, rel in PRODUCT_PATHS.items() if (root / rel).exists()}
        missing = [k for k in REQUIRED_PRODUCTS if k not in products]
        if missing:
            raise ODMError(f"Task {uuid} finished without {', '.join(missing)}; "
                           "re-run with dsm=true and dtm=true")
        return products

    def cancel(self, uuid: str) -> None:
        self._json(self.http.post(self._url("/task/cancel"), params=self._params(), data={"uuid": uuid},
                                  timeout=self.timeout_s))

    def remove(self, uuid: str) -> None:
        self._json(self.http.post(self._url("/task/remove"), params=self._params(), data={"uuid": uuid},
                                  timeout=self.timeout_s))
