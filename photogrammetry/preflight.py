"""
Survey preflight: is this set of photos worth an hour of reconstruction?

Reads every photo's EXIF/XMP (no image decoding) and reports what
OpenDroneMap will need: GPS on the photos (or a gcp_list.txt), one camera,
consistent flight height, and enough overlap. Errors stop a job before it is
uploaded to the worker; warnings are shown with the results.

Overlap is estimated from GPS spacing and the nadir photo footprint
(GSD x pixels). Along a flight line, consecutive photos give the forward
overlap; the distance to the nearest photo on another line gives the side
overlap. Both are approximations: they assume nadir photos and level ground.
"""
from __future__ import annotations

import math
from collections import Counter
from pathlib import Path
from statistics import median
from typing import Any, Dict, List, Optional

from photogrammetry.ingestion.drone_exif import DroneImageMetadata, extract_metadata_from_file
from photogrammetry.ingestion.odm_client import IMAGE_EXTENSIONS

MIN_PHOTOS = 5
MIN_GPS_SHARE = 0.5
FORWARD_OVERLAP_WARN = 0.60
SIDE_OVERLAP_WARN = 0.45
M_PER_DEG_LAT = 110_540.0
M_PER_DEG_LON_EQ = 111_320.0


def _local_xy(metas: List[DroneImageMetadata]) -> List[tuple]:
    lat0 = sum(m.latitude for m in metas) / len(metas)
    lon0 = sum(m.longitude for m in metas) / len(metas)
    kx = M_PER_DEG_LON_EQ * math.cos(math.radians(lat0))
    return [((m.longitude - lon0) * kx, (m.latitude - lat0) * M_PER_DEG_LAT) for m in metas]


def _overlaps(metas: List[DroneImageMetadata], footprint_short: float,
              footprint_long: float) -> Dict[str, Optional[float]]:
    """Forward / side overlap estimates from GPS positions in capture order."""
    if len(metas) < 3 or footprint_short <= 0:
        return {"forward": None, "side": None, "photo_spacing_m": None, "line_spacing_m": None}
    order = sorted(range(len(metas)), key=lambda i: (metas[i].timestamp or "", metas[i].filename))
    pts = _local_xy([metas[i] for i in order])
    steps = [math.dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
    typical = median(steps)
    along = [d for d in steps if 0 < d <= 2.5 * typical]          # drop turns between lines
    photo_spacing = median(along) if along else None

    # Nearest photo that is not a neighbour in the sequence = the adjacent flight line.
    cross = []
    for i, p in enumerate(pts):
        others = [math.dist(p, q) for j, q in enumerate(pts) if abs(i - j) > 2]
        if others:
            cross.append(min(others))
    line_spacing = median(cross) if cross else None
    forward = 1 - photo_spacing / footprint_short if photo_spacing else None
    side = 1 - line_spacing / footprint_long if line_spacing else None
    clamp = (lambda v: None if v is None else round(max(0.0, min(1.0, v)), 2))
    return {"forward": clamp(forward), "side": clamp(side),
            "photo_spacing_m": round(photo_spacing, 1) if photo_spacing else None,
            "line_spacing_m": round(line_spacing, 1) if line_spacing else None}


def _hull_area_m2(metas: List[DroneImageMetadata]) -> Optional[float]:
    if len(metas) < 3:
        return None
    from shapely.geometry import MultiPoint
    return round(MultiPoint(_local_xy(metas)).convex_hull.area, 0)


def analyse(folder: str | Path) -> Dict[str, Any]:
    folder = Path(folder)
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS)
    has_gcp = (folder / "gcp_list.txt").exists()
    errors: List[str] = []
    warnings: List[str] = []
    metas: List[DroneImageMetadata] = []
    unreadable: List[str] = []
    for f in files:
        try:
            metas.append(extract_metadata_from_file(str(f)))
        except Exception:  # noqa: BLE001 - a corrupt photo is a finding, not a crash
            unreadable.append(f.name)

    if unreadable:
        warnings.append(f"{len(unreadable)} photos could not be read and will likely be skipped: "
                        + ", ".join(unreadable[:5]) + (" …" if len(unreadable) > 5 else ""))
    if len(metas) < MIN_PHOTOS:
        errors.append(f"Only {len(metas)} readable photos; photogrammetry needs at least {MIN_PHOTOS} "
                      "overlapping photos (realistically 30+).")

    geo = [m for m in metas if m.has_gps]
    gps_share = len(geo) / len(metas) if metas else 0.0
    if metas and gps_share < MIN_GPS_SHARE and not has_gcp:
        errors.append(f"Only {len(geo)} of {len(metas)} photos have GPS and there is no gcp_list.txt: "
                      "the reconstruction could not be placed on the map.")
    elif metas and gps_share < 1.0:
        warnings.append(f"{len(metas) - len(geo)} photos have no GPS position.")

    cameras = Counter(m.camera_model for m in metas)
    if len(cameras) > 1:
        warnings.append("Photos come from several cameras (" + ", ".join(cameras) + "); "
                        "ODM calibrates each separately, which needs more photos per camera.")
    sizes = Counter((m.image_width_px, m.image_height_px) for m in metas)

    stats: Dict[str, Any] = {
        "photos": len(files),
        "readable": len(metas),
        "with_gps": len(geo),
        "has_gcp_file": has_gcp,
        "cameras": dict(cameras),
        "megapixels": round(median(w * h for w, h in sizes.elements()) / 1e6, 1) if metas else None,
    }

    usable = [m for m in geo if m.focal_length_mm > 0 and m.sensor_width_mm > 0 and m.altitude_agl > 0]
    if geo:
        stats["area_ha"] = round((_hull_area_m2(geo) or 0) / 10_000, 2)
        stats["altitude_source"] = Counter(m.altitude_source for m in geo).most_common(1)[0][0]
    if usable:
        agl = [m.altitude_agl for m in usable]
        gsd = median(m.gsd_cm_per_pixel for m in usable)
        fw = median(m.footprint_width_m for m in usable)
        fh = median(m.footprint_height_m for m in usable)
        stats.update({
            "flight_height_m": round(median(agl), 1),
            "flight_height_range_m": [round(min(agl), 1), round(max(agl), 1)],
            "gsd_cm": round(gsd, 2),
            "photo_footprint_m": [round(fw, 1), round(fh, 1)],
            "overlap": _overlaps(usable, min(fw, fh), max(fw, fh)),
        })
        if stats["altitude_source"] != "xmp-relative":
            warnings.append("Flight height comes from GPS altitude, which some cameras record above sea "
                            "level and others above take-off; GSD and overlap are estimates.")
        if min(agl) > 0 and max(agl) / min(agl) > 1.3:
            warnings.append(f"Flight height varies from {min(agl):.0f} to {max(agl):.0f} m; resolution "
                            "will vary across the survey.")
        ov = stats["overlap"]
        if ov["forward"] is not None and ov["forward"] < FORWARD_OVERLAP_WARN:
            warnings.append(f"Forward overlap looks like ~{ov['forward']:.0%} (aim for 70–80 %); "
                            "gaps or failed matching are likely.")
        if ov["side"] is not None and ov["side"] < SIDE_OVERLAP_WARN:
            warnings.append(f"Side overlap looks like ~{ov['side']:.0%} (aim for 60–70 %).")
    elif geo:
        warnings.append("Camera focal length or sensor size is not recorded; GSD and overlap cannot be "
                        "estimated.")

    known_pitch = [m for m in metas if m.gimbal_pitch_known]
    oblique = [m for m in known_pitch if m.gimbal_pitch > -70]
    if oblique:
        stats["oblique_photos"] = len(oblique)
    return {"ok": not errors, "errors": errors, "warnings": warnings, "stats": stats}


def summary_lines(report: Dict[str, Any]) -> List[str]:
    """Human-readable lines for the CLI and logs."""
    s = report["stats"]
    lines = [f"{s['readable']}/{s['photos']} photos readable, {s['with_gps']} with GPS"
             + (", gcp_list.txt present" if s.get("has_gcp_file") else "")]
    if s.get("gsd_cm"):
        ov = s.get("overlap", {})
        fwd = f"{ov['forward']:.0%}" if ov.get("forward") is not None else "?"
        side = f"{ov['side']:.0%}" if ov.get("side") is not None else "?"
        lines.append(f"flight ~{s['flight_height_m']} m, GSD ~{s['gsd_cm']} cm/px, "
                     f"area {s.get('area_ha', '?')} ha, overlap forward ~{fwd} / side ~{side}")
    lines += [f"ERROR: {e}" for e in report["errors"]]
    lines += [f"warning: {w}" for w in report["warnings"]]
    return lines
