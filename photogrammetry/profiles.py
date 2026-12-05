"""
Processing profiles: pick how much quality a machine can afford.

Photogrammetry cost grows with photo count, photo size and the quality knobs.
A laptop with 8 GB and integrated graphics cannot run what a 64 GB workstation
with an NVIDIA card can. Each profile is a complete, tested set of OpenDroneMap
options; `recommend_profile` chooses the best one a worker can finish without
running out of memory, and users can always override it.

Accelerator: NodeODM runs on CPU (`opendronemap/nodeodm`) or uses an NVIDIA GPU
for feature extraction and dense matching (`opendronemap/nodeodm:gpu`, needs
the NVIDIA container toolkit). Profiles work on both; the GPU only changes speed.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class ProcessingProfile:
    id: str
    label: str
    summary: str
    odm_options: Dict[str, Any]
    # Memory model: GB = base + per_image_gb * images * (megapixels / 12)
    base_gb: float
    per_image_gb: float
    min_cores: int
    produces_mesh: bool
    produces_3d_tiles: bool
    gpu_recommended: bool = False
    extraction: Dict[str, float] = field(default_factory=dict)

    def estimate_memory_gb(self, image_count: int, megapixels: float = 12.0) -> float:
        return round(self.base_gb + self.per_image_gb * image_count * max(megapixels, 1.0) / 12.0, 1)

    def options_list(self, overrides: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        opts = dict(self.odm_options)
        opts.update(overrides or {})
        return [{"name": k, "value": v} for k, v in opts.items()]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


_COMMON = {"dsm": True, "dtm": True, "auto-boundary": True, "pc-las": True}

PROFILES: Dict[str, ProcessingProfile] = {p.id: p for p in (
    ProcessingProfile(
        id="lite",
        label="Lite",
        summary="Laptops and integrated graphics. Low-detail surfaces, no textured mesh. "
                "Good enough to find buildings and their heights.",
        odm_options={**_COMMON, "feature-quality": "low", "pc-quality": "lowest",
                     "dem-resolution": 20, "orthophoto-resolution": 10, "skip-3dmodel": True,
                     "skip-report": True, "matcher-neighbors": 8, "optimize-disk-space": True},
        base_gb=1.5, per_image_gb=0.025, min_cores=2,
        produces_mesh=False, produces_3d_tiles=False,
        extraction={"simplify_m": 1.0, "min_area_m2": 40.0},
    ),
    ProcessingProfile(
        id="standard",
        label="Standard",
        summary="Most desktops (16 GB). Sharp orthophoto and elevation models, textured mesh and "
                "3D Tiles for the globe.",
        odm_options={**_COMMON, "feature-quality": "medium", "pc-quality": "medium",
                     "dem-resolution": 10, "orthophoto-resolution": 5, "3d-tiles": True,
                     "skip-report": True},
        base_gb=2.0, per_image_gb=0.05, min_cores=4,
        produces_mesh=True, produces_3d_tiles=True,
    ),
    ProcessingProfile(
        id="high",
        label="High",
        summary="Workstations (32 GB+). Dense point cloud, 5 cm DEMs, 3D Tiles for the globe.",
        odm_options={**_COMMON, "feature-quality": "high", "pc-quality": "high",
                     "dem-resolution": 5, "orthophoto-resolution": 3, "3d-tiles": True,
                     "mesh-octree-depth": 11},
        base_gb=3.0, per_image_gb=0.12, min_cores=8,
        produces_mesh=True, produces_3d_tiles=True,
        extraction={"simplify_m": 0.4},
    ),
    ProcessingProfile(
        id="ultra",
        label="Ultra",
        summary="Servers or NVIDIA GPU workers (64 GB+). Full-resolution matching and the "
                "densest point cloud; slowest.",
        odm_options={**_COMMON, "feature-quality": "ultra", "pc-quality": "ultra",
                     "dem-resolution": 2.5, "orthophoto-resolution": 2, "3d-tiles": True,
                     "mesh-octree-depth": 12, "mesh-size": 400000, "pc-classify": True},
        base_gb=4.0, per_image_gb=0.3, min_cores=8,
        produces_mesh=True, produces_3d_tiles=True, gpu_recommended=True,
        extraction={"simplify_m": 0.3},
    ),
)}

PROFILE_ORDER = ["lite", "standard", "high", "ultra"]
DEFAULT_PROFILE = "standard"
# Leave room for the OS and the API itself.
MEMORY_HEADROOM = 0.85


def get_profile(profile_id: Optional[str]) -> ProcessingProfile:
    pid = (profile_id or DEFAULT_PROFILE).lower()
    if pid not in PROFILES:
        raise KeyError(f"Unknown profile {profile_id!r}; choose one of {', '.join(PROFILE_ORDER)}")
    return PROFILES[pid]


def recommend_profile(image_count: int, total_memory_gb: float, cpu_cores: int,
                      megapixels: float = 12.0, has_gpu: bool = False,
                      available_memory_gb: Optional[float] = None) -> Dict[str, Any]:
    """Best profile a worker can finish, plus a verdict for every profile.

    Fit is judged on total memory (a worker's steady state). When the worker is
    busy right now, `available_memory_gb` only adds a warning.
    """
    budget = total_memory_gb * MEMORY_HEADROOM
    verdicts = []
    best = None
    for pid in PROFILE_ORDER:
        p = PROFILES[pid]
        need = p.estimate_memory_gb(image_count, megapixels)
        reasons = []
        if need > budget:
            reasons.append(f"needs ~{need} GB RAM, worker has {total_memory_gb:.0f} GB")
        if cpu_cores < p.min_cores:
            reasons.append(f"needs {p.min_cores}+ CPU cores, worker has {cpu_cores}")
        fits = not reasons
        if fits and p.gpu_recommended and not has_gpu:
            reasons.append("runs, but slowly without an NVIDIA GPU worker")
        if fits and available_memory_gb is not None and need > available_memory_gb:
            reasons.append(f"only {available_memory_gb:.1f} GB free right now; close other work "
                           "or wait for queued jobs")
        verdicts.append({"id": pid, "label": p.label, "fits": fits, "estimated_memory_gb": need,
                         "notes": reasons})
        if fits:
            best = pid
    return {
        "recommended": best or "lite",
        "fits_any": best is not None,
        "profiles": verdicts,
        "inputs": {"image_count": image_count, "megapixels": megapixels,
                   "total_memory_gb": round(total_memory_gb, 1), "cpu_cores": cpu_cores, "has_gpu": has_gpu,
                   "available_memory_gb": available_memory_gb},
    }


def detect_local_hardware() -> Dict[str, Any]:
    """What this machine has: RAM, cores, NVIDIA GPUs. Used when the worker is local."""
    mem_gb = 0.0
    avail_gb: Optional[float] = None
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    mem_gb = int(line.split()[1]) / 1024 / 1024
                elif line.startswith("MemAvailable:"):
                    avail_gb = round(int(line.split()[1]) / 1024 / 1024, 1)
    except OSError:
        try:
            mem_gb = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3
        except (ValueError, OSError, AttributeError):
            mem_gb = 0.0

    gpus: List[Dict[str, Any]] = []
    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5, check=True).stdout
            for line in out.strip().splitlines():
                name, mem = [x.strip() for x in line.split(",", 1)]
                gpus.append({"name": name, "memory_gb": round(int(mem) / 1024, 1), "vendor": "NVIDIA"})
        except (subprocess.SubprocessError, ValueError, OSError):
            pass

    return {
        "platform": platform.system(),
        "cpu_cores": os.cpu_count() or 1,
        "total_memory_gb": round(mem_gb, 1),
        "available_memory_gb": avail_gb,
        "gpus": gpus,
        "cuda_capable": bool(gpus),
    }


def worker_hardware(odm_info: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Normalise NodeODM /info into the same shape as detect_local_hardware."""
    if not odm_info:
        return {}
    return {
        "cpu_cores": int(odm_info.get("cpuCores") or 0),
        "total_memory_gb": round((odm_info.get("totalMemory") or 0) / 1024 ** 3, 1),
        "available_memory_gb": round((odm_info.get("availableMemory") or 0) / 1024 ** 3, 1),
        "engine_version": odm_info.get("engineVersion"),
        "queue": odm_info.get("taskQueueCount"),
        "max_images": odm_info.get("maxImages"),
    }
