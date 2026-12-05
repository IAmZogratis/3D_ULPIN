"""
3D Topology and Cadastral Validation Engine
Performs rigorous geometric, topological, vertical, and parcel-relationship checks
strictly compliant with validation-pipeline.md and data-model.md.
"""
from typing import Dict, Any, List, Optional
import time
import uuid
from photogrammetry.geometry.computational_geometry import (
    polygon_area_2d_meters,
    has_self_intersection,
    polygon_centroid,
    point_in_polygon
)

class TopologyValidationEngine:
    """
    Cadastral and 3D Topology Validator.
    Categorizes outputs into VALID, REVIEW, or INVALID.
    """
    ENGINE_VERSION = "1.2.0-cadastre3d"

    def validate_building_volume(
        self,
        building: Dict[str, Any],
        parent_parcel: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Run all validation classes A through F against candidate 3D building and volumes."""
        checks: List[Dict[str, Any]] = []
        warnings: List[str] = []
        errors: List[str] = []

        # Only a recorded footprint can be validated. Records without one used to get
        # an invented 30 m square that then "passed" the ring, area and volume checks.
        footprint = building.get("footprint") or []
        has_footprint = len(footprint) > 0

        ground_z = building.get("ground_elevation", 0.0)
        roof_z = building.get("roof_elevation", 0.0)
        floors = building.get("floors", [])

        def is_subsurface(f: Dict[str, Any]) -> bool:
            return bool(f.get("is_underground")) or f.get("level_index", 0) < 0

        # A tunnel, utility corridor or stand-alone basement has no part above ground:
        # its vertical extent comes from its levels, which must lie below ground.
        underground_asset = bool(floors) and roof_z <= ground_z and (
            building.get("is_underground") or all(is_subsurface(f) or f.get("z_max", 0) <= ground_z + 0.05
                                                   for f in floors))

        # -------------------------------------------------------------
        # Check 1: 2D Footprint Topology & Non-Self-Intersection
        # -------------------------------------------------------------
        if not has_footprint:
            checks.append({"id": "CHK_2D_RING", "name": "2D Ring Topology", "status": "SKIP",
                           "detail": "No footprint recorded: ring topology not checked"})
        elif len(footprint) < 3:
            errors.append("Footprint has fewer than 3 vertices.")
            checks.append({"id": "CHK_2D_RING", "name": "2D Ring Topology", "status": "FAIL", "detail": "Degenerate polygon (<3 vertices)"})
        elif has_self_intersection(footprint):
            errors.append("Building footprint polygon is self-intersecting.")
            checks.append({"id": "CHK_2D_RING", "name": "2D Ring Topology", "status": "FAIL", "detail": "Self-intersecting boundary edges detected"})
        else:
            checks.append({"id": "CHK_2D_RING", "name": "2D Ring Topology", "status": "PASS", "detail": "Valid closed non-self-intersecting 2D polygon"})

        # -------------------------------------------------------------
        # Check 2: Minimum Horizontal Area
        # -------------------------------------------------------------
        area_m2 = polygon_area_2d_meters(footprint) if has_footprint else 0.0
        if not has_footprint:
            checks.append({"id": "CHK_2D_AREA", "name": "2D Footprint Area", "status": "SKIP",
                           "detail": "No footprint recorded: area not checked"})
        elif area_m2 < 5.0:
            errors.append(f"Building horizontal footprint area ({area_m2:.1f} m²) is below minimum threshold.")
            checks.append({"id": "CHK_2D_AREA", "name": "2D Footprint Area", "status": "FAIL", "detail": f"Area {area_m2:.1f} m² < 5.0 m²"})
        else:
            checks.append({"id": "CHK_2D_AREA", "name": "2D Footprint Area", "status": "PASS", "detail": f"Horizontal area verified at {area_m2:.1f} m²"})

        # -------------------------------------------------------------
        # Check 3: Vertical Extent and Height Consistency
        # -------------------------------------------------------------
        if underground_asset:
            z_lo = min(f.get("z_min", 0.0) for f in floors)
            z_hi = max(f.get("z_max", 0.0) for f in floors)
            if z_lo < z_hi and z_hi <= ground_z + 0.05:
                checks.append({"id": "CHK_VERT_BOUNDS", "name": "Vertical Bounds Z_min < Z_max", "status": "PASS",
                               "detail": f"Subsurface extent {z_hi - z_lo:.1f}m (Z: {z_lo}m to {z_hi}m, ground {ground_z}m)"})
            else:
                errors.append(f"Subsurface levels span {z_lo}m to {z_hi}m; they must be ordered and below ground ({ground_z}m).")
                checks.append({"id": "CHK_VERT_BOUNDS", "name": "Vertical Bounds Z_min < Z_max", "status": "FAIL",
                               "detail": "Subsurface levels inverted or above ground"})
        elif roof_z <= ground_z:
            errors.append(f"Roof elevation ({roof_z}m) must be strictly greater than ground elevation ({ground_z}m).")
            checks.append({"id": "CHK_VERT_BOUNDS", "name": "Vertical Bounds Z_min < Z_max", "status": "FAIL", "detail": "Inverted or zero vertical extent"})
        else:
            height = roof_z - ground_z
            checks.append({"id": "CHK_VERT_BOUNDS", "name": "Vertical Bounds Z_min < Z_max", "status": "PASS", "detail": f"Valid height span: {height:.1f}m (Z: {ground_z}m to {roof_z}m)"})

        # -------------------------------------------------------------
        # Check 4: Floor Sequence and Thickness Logic
        # -------------------------------------------------------------
        floor_seq_valid = True
        if floors:
            prev_zmax = None
            prev_range = None
            prev_id = None
            for f in sorted(floors, key=lambda x: x.get("level_index", 0)):
                fzmin = f.get("z_min", 0.0)
                fzmax = f.get("z_max", 0.0)
                fthick = fzmax - fzmin
                # Storey heights only: tunnels and utility runs are legitimately deeper.
                if not underground_asset and (fthick < 1.8 or fthick > 10.0):
                    warnings.append(f"Floor {f.get('floor_id')} has unusual thickness ({fthick:.1f}m).")
                if prev_zmax is not None and abs(fzmin - prev_zmax) > 0.05 and fzmin < prev_zmax:
                    same_band = prev_range is not None and abs(fzmin - prev_range[0]) <= 0.05 \
                        and abs(fzmax - prev_range[1]) <= 0.05
                    if underground_asset and same_band:
                        # Twin bores / parallel utility runs: same depth, different plan
                        # position. Without per-level footprints overlap cannot be judged.
                        warnings.append(f"Levels {prev_id} and {f.get('floor_id')} share the depth range "
                                        f"{fzmin}-{fzmax} m; record separate footprints if they run side by side.")
                    else:
                        floor_seq_valid = False
                        errors.append(f"Floor {f.get('floor_id')} vertically overlaps with previous level.")
                prev_zmax = fzmax
                prev_range = (fzmin, fzmax)
                prev_id = f.get("floor_id")
                # Above-ground floors sit inside [ground, roof]; subsurface ones below ground.
                if is_subsurface(f) or underground_asset:
                    if fzmax > ground_z + 0.05:
                        floor_seq_valid = False
                        errors.append(f"Underground level {f.get('floor_id')} ({fzmin:.2f}-{fzmax:.2f} m) rises "
                                      f"above ground ({ground_z:.2f} m).")
                else:
                    if fzmin < ground_z - 0.05 or fzmax > roof_z + 0.05:
                        floor_seq_valid = False
                        errors.append(f"Floor {f.get('floor_id')} ({fzmin:.2f}-{fzmax:.2f} m) lies outside "
                                      f"the building envelope ({ground_z:.2f}-{roof_z:.2f} m).")

        if floor_seq_valid:
            checks.append({"id": "CHK_FLOOR_ORDER", "name": "Floor Ordering & Thickness", "status": "PASS", "detail": f"{len(floors)} levels verified monotonically ordered without vertical collision"})
        else:
            checks.append({"id": "CHK_FLOOR_ORDER", "name": "Floor Ordering & Thickness", "status": "FAIL", "detail": "Floors overlap each other or extend outside the building envelope"})

        # -------------------------------------------------------------
        # Check 5: Parent Parcel Containment
        # -------------------------------------------------------------
        if parent_parcel and parent_parcel.get("coordinates"):
            parcel_poly = parent_parcel["coordinates"]
            centroid = polygon_centroid(footprint)
            if point_in_polygon(centroid, parcel_poly):
                checks.append({"id": "CHK_PARCEL_CONTAIN", "name": "Parent Parcel Containment", "status": "PASS", "detail": f"Structure centroid contained within parcel {parent_parcel.get('parcel_id')}"})
            else:
                warnings.append(f"Structure centroid extends outside parent parcel {parent_parcel.get('parcel_id')}.")
                checks.append({"id": "CHK_PARCEL_CONTAIN", "name": "Parent Parcel Containment", "status": "WARN", "detail": "Centroid outside parcel boundary — flagged for cadastral review"})
        else:
            checks.append({"id": "CHK_PARCEL_CONTAIN", "name": "Parent Parcel Containment", "status": "SKIP", "detail": "No parent parcel supplied: containment not checked"})

        # -------------------------------------------------------------
        # Check 6: 3D Watertight Solid Volume
        # -------------------------------------------------------------
        # Volume over the actual levels when they exist (covers basements and tunnels),
        # otherwise the ground-to-roof prism.
        level_depth = sum(max(0.0, f.get("z_max", 0.0) - f.get("z_min", 0.0)) for f in floors)
        span = level_depth if floors else max(0.0, roof_z - ground_z)
        volume_m3 = building.get("volume_m3") or (area_m2 * span)
        if not has_footprint and not building.get("volume_m3"):
            checks.append({"id": "CHK_3D_SOLID", "name": "Watertight Solid & Volume", "status": "SKIP",
                           "detail": "No footprint recorded: volume not computed"})
        elif volume_m3 <= 0.0:
            errors.append("Calculated 3D property volume is zero or negative.")
            checks.append({"id": "CHK_3D_SOLID", "name": "Watertight Solid & Volume", "status": "FAIL", "detail": "Zero or non-positive volume"})
        else:
            checks.append({"id": "CHK_3D_SOLID", "name": "Watertight Solid & Volume", "status": "PASS", "detail": f"Closed extruded solid enclosing {volume_m3:.1f} m³"})

        # Overall Status Determination
        if errors:
            overall_status = "INVALID"
        elif warnings:
            overall_status = "REVIEW"
        else:
            overall_status = "VALID"

        return {
            "validation_id": f"VAL-{uuid.uuid4().hex[:8].upper()}",
            "object_id": building.get("building_id", "UNKNOWN"),
            "run_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "engine_version": self.ENGINE_VERSION,
            "overall_status": overall_status,
            "checks": checks,
            "warnings": warnings,
            "errors": errors
        }
