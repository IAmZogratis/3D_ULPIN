"""Turn job results into the building records the main app serves (/api/buildings)."""
from __future__ import annotations

from typing import Any, Dict, List

try:
    from services.api.store import BUILDINGS_DB
except ImportError:  # pragma: no cover - the store ships with the repo
    BUILDINGS_DB: Dict[str, List[dict]] = {}


def to_app_building(rec: Dict[str, Any], job: Any) -> Dict[str, Any]:
    lon, lat = rec["centroid"]
    checks = [{"id": c["id"], "label": f"{c['name']}: {c['detail']}", "status": c["status"]}
              for c in rec["validation"]["checks"]]
    floors = [{
        "floor_id": f["floor_id"],
        "level_index": f["level_index"],
        "label": f["level_name"],
        "z_min": f["z_min"],
        "z_max": f["z_max"],
        "confidence": "INFERRED",
        "status": rec["validation"]["overall_status"],
    } for f in rec["floors"]]
    return {
        "building_id": rec["building_id"],
        "name": f"{job.name} - building {rec['index'] + 1}",
        "city": job.city,
        "lat": lat,
        "lon": lon,
        "footprint": rec["footprint"],
        "ground_elevation": rec["ground_elevation"],
        "roof_elevation": rec["roof_elevation"],
        "height": rec["height"],
        "floor_count": len(floors),
        "area_m2": rec["area_m2"],
        "source": f"Drone photogrammetry (OpenDroneMap, {job.profile} profile)",
        "confidence": "DERIVED",
        "validation_status": rec["validation"]["overall_status"],
        "prototype_3d_id": rec["prototype_3d_id"],
        "data_label": "DERIVED",
        "is_underground": False,
        "parent_parcel_id": None,
        "photogrammetry_job": job.id,
        "extraction_confidence": rec["confidence"],
        "provenance": {
            "source_dataset": f"Drone survey {job.survey_id} ({job.image_count} photos)",
            "crs": "EPSG:4326 (footprint); " + rec.get("crs", ""),
            "acquired_at": rec["provenance"]["processed_at"],
            "processing_version": rec["provenance"]["processing_engine"],
            "operator": "3D-ULPIN photogrammetry pipeline",
            "transformations": ["Structure-from-Motion", "Multi-View Stereo", "DSM - DTM",
                                "Building extraction", "Vertical slicing", "Topology validation"],
            "legal_status": rec["provenance"]["legal_status"],
        },
        "floors": floors,
        "validation_checks": checks,
    }


def publish_result(job: Any, result: Dict[str, Any]) -> int:
    """Replace this job's buildings in the city list. Returns how many were added."""
    city = job.city
    existing = [b for b in BUILDINGS_DB.get(city, []) if b.get("photogrammetry_job") != job.id]
    new = [to_app_building(r, job) for r in result["buildings"]]
    BUILDINGS_DB[city] = new + existing
    return len(new)
