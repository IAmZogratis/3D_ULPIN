"""
Shared post-processing: ODM products -> buildings -> floors -> validation -> files.

Used by the CLI (run_survey.py) and the jobs API, so both produce identical
records.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from photogrammetry.geometry.building_extraction import ExtractionParams, extract_buildings
from photogrammetry.geometry.vertical_slicer import VerticalPropertySlicer, generate_prototype_3d_id
from photogrammetry.ingestion.odm_client import PRODUCT_PATHS, REQUIRED_PRODUCTS
from photogrammetry.overlays import build_overlays
from photogrammetry.validation.engine import TopologyValidationEngine

METHOD = ("nDSM = DSM - DTM; pixels >= min height, not vegetation (excess green); point-cloud height "
          "spread rejects tree canopy; smooth roof cores grown over elevated area; connected "
          "components; Douglas-Peucker simplification")


def products_from_dir(odm_dir: str | Path) -> Dict[str, Path]:
    """Locate ODM products in an output folder; raises FileNotFoundError if core ones are missing."""
    odm_dir = Path(odm_dir)
    products = {k: odm_dir / rel for k, rel in PRODUCT_PATHS.items() if (odm_dir / rel).exists()}
    missing = [k for k in REQUIRED_PRODUCTS if k not in products]
    if missing:
        raise FileNotFoundError(f"{odm_dir} is missing {', '.join(missing)}")
    return products


def survey_fingerprint(images: List[Path]) -> str:
    """Stable id for a set of photos: the same photos give the same survey id."""
    h = hashlib.sha256()
    for img in sorted(images, key=lambda p: p.name):
        h.update(img.name.encode())
        h.update(str(img.stat().st_size).encode())
    return h.hexdigest()[:10].upper()


def build_records(extraction: Dict[str, Any], survey_id: str, city: str, country_code: str,
                  products: Dict[str, Path], odm_meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    slicer = VerticalPropertySlicer()
    validator = TopologyValidationEngine()
    city_code = city[:3].upper()
    country_code = country_code[:2].upper()
    processed_at = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    records = []
    for b in extraction["buildings"]:
        building_id = f"{city_code}-UAV-{survey_id}-{b['index']:03d}"
        roof = b["ground_elevation"] + b["height"]
        sliced = slicer.slice_building(
            building_id=building_id,
            country=country_code,
            city=city,
            footprint=b["footprint"],
            ground_elevation=b["ground_elevation"],
            roof_elevation=roof,
            parent_parcel_id="UNASSIGNED",
            has_underground=False,      # a drone cannot see basements
            units_per_floor=1,
            floor_count=b["estimated_floors"],
            confidence="INFERRED",      # floors come from height, not plans
        )
        report = validator.validate_building_volume({
            "building_id": building_id,
            "footprint": b["footprint"],
            "ground_elevation": b["ground_elevation"],
            "roof_elevation": roof,
            "floors": sliced["floors"],
        }, None)
        records.append({
            "building_id": building_id,
            "prototype_3d_id": generate_prototype_3d_id(
                country_code=country_code, city_code=city_code, building_ref=building_id,
                height=b["height"], floor_count=sliced["total_floors"]),
            **b,
            "floors": sliced["floors"],
            "property_volumes": sliced["property_volumes"],
            "validation": report,
            "confidence_class": "DERIVED",
            "provenance": {
                "source": f"Drone survey {survey_id}",
                "processing_engine": f"OpenDroneMap {odm_meta.get('engine_version') or ''}".strip(),
                "odm_task": odm_meta.get("uuid"),
                "profile": odm_meta.get("profile"),
                "method": METHOD,
                "processed_at": processed_at,
                "legal_status": "NOT A LEGAL BOUNDARY - derived geometry for review",
            },
        })
    return records


def to_geojson(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    feats = []
    for r in records:
        ring = r["footprint"] + [r["footprint"][0]]
        props = {k: r[k] for k in ("building_id", "prototype_3d_id", "area_m2", "height", "ground_elevation",
                                   "roof_elevation", "estimated_floors", "confidence", "confidence_class")}
        props["validation_status"] = r["validation"]["overall_status"]
        feats.append({"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
                      "properties": props})
    return {"type": "FeatureCollection", "features": feats}


def process_products(products: Dict[str, Path], out_dir: str | Path, survey_id: str, city: str,
                     country_code: str = "IN", params: Optional[ExtractionParams] = None,
                     odm_meta: Optional[Dict[str, Any]] = None, debug: bool = False) -> Dict[str, Any]:
    """Run extraction + slicing + validation and write buildings.json / buildings.geojson."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    odm_meta = odm_meta or {}
    extraction = extract_buildings(products["dsm"], products["dtm"], products.get("orthophoto"),
                                   params or ExtractionParams(),
                                   debug_dir=out_dir / "debug" if debug else None,
                                   point_cloud_path=products.get("point_cloud"))
    records = build_records(extraction, survey_id, city, country_code, products, odm_meta)
    result = {
        "survey_id": survey_id,
        "city": city,
        "country_code": country_code[:2].upper(),
        "stats": extraction["stats"],
        "products": {k: str(Path(v).relative_to(out_dir)) if Path(v).is_relative_to(out_dir) else str(v)
                     for k, v in products.items()},
        "buildings": records,
    }
    result["overlays"] = build_overlays(products, out_dir, result)
    (out_dir / "buildings.json").write_text(json.dumps(result, indent=2))
    (out_dir / "buildings.geojson").write_text(json.dumps(to_geojson(records)))
    return result
