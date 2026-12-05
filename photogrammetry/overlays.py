"""
Web overlays for a finished survey: what the browser needs to show the
reconstruction on a map or the 3D globe.

- `orthophoto.png`: the ODM orthophoto warped to EPSG:4326 (so it drapes as a
  plain lon/lat rectangle in Cesium and in the 2D preview), downsampled to at
  most `max_px` on its longer side, transparent outside the survey.
- `tileset`: the ODM 3D Tiles mesh, when the profile produced one, plus the
  survey's ground elevation and centre so the client can align its vertical
  datum (ODM heights follow the photos' GPS altitude, usually above mean sea
  level; Cesium uses ellipsoid heights).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np

try:
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.transform import from_bounds
    from rasterio.warp import calculate_default_transform, reproject, transform_bounds
except ImportError:  # pragma: no cover - rasterio is a hard dependency of the pipeline
    rasterio = None

OVERLAY_DIR = "overlays"


def _write_png(path: Path, rgba: np.ndarray) -> None:
    from PIL import Image
    Image.fromarray(np.moveaxis(rgba, 0, -1), mode="RGBA").save(path, optimize=True)


def orthophoto_overlay(ortho_path: Path, out_dir: Path, max_px: int = 4096) -> Dict[str, Any]:
    """Warp the orthophoto to EPSG:4326 and save a transparent PNG. Returns its metadata."""
    with rasterio.open(ortho_path) as src:
        dst_crs = "EPSG:4326"
        transform, width, height = calculate_default_transform(src.crs, dst_crs, src.width, src.height,
                                                               *src.bounds)
        scale = max(width, height) / max_px if max(width, height) > max_px else 1.0
        width, height = max(1, int(round(width / scale))), max(1, int(round(height / scale)))
        west, south, east, north = transform_bounds(src.crs, dst_crs, *src.bounds, densify_pts=21)
        transform = from_bounds(west, south, east, north, width, height)

        bands = min(src.count, 4)
        out = np.zeros((4, height, width), dtype=np.uint8)
        for i in range(1, min(bands, 3) + 1):
            reproject(rasterio.band(src, i), out[i - 1], src_transform=src.transform, src_crs=src.crs,
                      dst_transform=transform, dst_crs=dst_crs, resampling=Resampling.average)
        # Alpha: ODM writes a 4th alpha band; otherwise derive it from the nodata mask.
        if src.count >= 4:
            reproject(rasterio.band(src, 4), out[3], src_transform=src.transform, src_crs=src.crs,
                      dst_transform=transform, dst_crs=dst_crs, resampling=Resampling.nearest)
        else:
            mask = src.dataset_mask()
            reproject(mask, out[3], src_transform=src.transform, src_crs=src.crs, dst_transform=transform,
                      dst_crs=dst_crs, resampling=Resampling.nearest)
        if bands < 3:                       # single-band ortho: grey
            out[1] = out[0]
            out[2] = out[0]

    target = out_dir / OVERLAY_DIR / "orthophoto.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    _write_png(target, out)
    return {"path": f"{OVERLAY_DIR}/orthophoto.png", "bounds": [west, south, east, north],
            "width": width, "height": height}


def tileset_overlay(products: Dict[str, Path], out_dir: Path, ground_elevation: Optional[float],
                    center: Optional[list]) -> Optional[Dict[str, Any]]:
    tileset = products.get("tileset")
    if not tileset or not Path(tileset).exists():
        return None
    try:
        json.loads(Path(tileset).read_text())          # reject a truncated tileset early
    except ValueError:
        return None
    # `path` is relative to odm/3d_tiles: the API serves that folder at /jobs/<id>/tiles/.
    try:
        path = Path(tileset).resolve().relative_to((out_dir / "odm" / "3d_tiles").resolve()).as_posix()
    except ValueError:            # products outside the run folder (CLI --odm-dir)
        path = str(Path(tileset).resolve())
    return {"path": path, "ground_elevation": ground_elevation, "center": center}


def build_overlays(products: Dict[str, Path], out_dir: str | Path, result: Dict[str, Any]) -> Dict[str, Any]:
    """Create every overlay the products allow; failures are recorded, not raised."""
    out_dir = Path(out_dir)
    overlays: Dict[str, Any] = {}
    if rasterio is None:
        return {"error": "rasterio not installed"}
    if products.get("orthophoto"):
        try:
            overlays["orthophoto"] = orthophoto_overlay(Path(products["orthophoto"]), out_dir)
        except Exception as exc:  # noqa: BLE001 - an overlay must not fail the job
            overlays["orthophoto_error"] = str(exc)[:500]

    buildings = result.get("buildings") or []
    ground = float(np.median([b["ground_elevation"] for b in buildings])) if buildings else None
    if overlays.get("orthophoto"):
        w, s, e, n = overlays["orthophoto"]["bounds"]
        center = [(w + e) / 2, (s + n) / 2]
    elif buildings:
        center = [float(np.mean([b["centroid"][0] for b in buildings])),
                  float(np.mean([b["centroid"][1] for b in buildings]))]
    else:
        center = None
    if ground is None and products.get("dtm"):
        try:
            with rasterio.open(products["dtm"]) as dtm:
                arr = dtm.read(1, masked=True)
                ground = float(np.ma.median(arr)) if arr.count() else None
        except Exception:  # noqa: BLE001
            ground = None

    tiles = tileset_overlay(products, out_dir, ground, center)
    if tiles:
        overlays["tileset"] = tiles
    overlays["center"] = center
    overlays["ground_elevation"] = ground
    return overlays
