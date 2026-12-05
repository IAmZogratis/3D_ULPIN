"""
Vertical Property Slicer
Delineates 3D volumetric parcels (PropertyVolume) across building levels,
generating vertical boundaries, elevation bounds (z_min, z_max), and 3D ULPIN identifiers.
"""
from typing import List, Dict, Any, Optional
from photogrammetry.geometry.computational_geometry import calculate_3d_volume_m3

try:
    from services.identifiers.generator import generate_prototype_3d_id
except ImportError:
    import hashlib
    def generate_prototype_3d_id(country_code: str, city_code: str, building_ref: str, height: float, floor_count: int, is_underground: bool = False) -> str:
        salt = f"{country_code}:{city_code}:{building_ref}:{height:.2f}:{floor_count}:{is_underground}"
        digest = hashlib.sha256(salt.encode("utf-8")).hexdigest()[:12]
        prefix = f"3D-{country_code.upper()}-{city_code.upper()}"
        if is_underground:
            return f"{prefix}-UG-{digest}"
        return f"{prefix}-{digest}"


class VerticalPropertySlicer:
    """
    Subdivides an extracted 3D building solid into discrete vertical property volumes
    (floors, apartments, and basements) conforming to data-model.md.
    """

    def slice_building(
        self,
        building_id: str,
        country: str,
        city: str,
        footprint: List[List[float]],
        ground_elevation: float,
        roof_elevation: float,
        parent_parcel_id: str,
        has_underground: bool = True,
        units_per_floor: int = 2,
        floor_count: Optional[int] = None,
        confidence: str = "INFERRED",
    ) -> Dict[str, Any]:
        """
        Produce structured floors and 3D volumetric units for a building solid.

        The above-ground floors exactly fill [ground_elevation, roof_elevation]:
        the ground floor is taller (4 m nominal vs 3 m), and all heights are
        scaled so the top slab meets the roof. Pass `floor_count` when it is
        known (building plan, RERA record); otherwise it is inferred from the
        height. `confidence` is recorded on every volume. A basement, when
        requested, is always ASSUMED: no aerial sensor observes it.
        """
        height = max(3.0, roof_elevation - ground_elevation)
        typical_floor_height = 3.0
        ground_floor_height = 4.0
        if floor_count is None:
            if height <= ground_floor_height:
                floor_count = 1
            else:
                floor_count = 1 + int(round((height - ground_floor_height) / typical_floor_height))
        floor_count = max(1, int(floor_count))
        nominal = [ground_floor_height] + [typical_floor_height] * (floor_count - 1)
        scale = height / sum(nominal)
        floor_heights = [h * scale for h in nominal]

        floors: List[Dict[str, Any]] = []
        property_volumes: List[Dict[str, Any]] = []

        # 1. Underground / Basement Volume
        if has_underground:
            b_height = 3.5
            b_zmin = round(ground_elevation - b_height, 2)
            b_zmax = round(ground_elevation, 2)
            b_vol_id = f"{building_id}-VOL-B1"
            b_ulpin = generate_prototype_3d_id(
                country_code=country[:2].upper(),
                city_code=city[:3].upper(),
                building_ref=building_id,
                height=b_height,
                floor_count=1,
                is_underground=True
            )

            floors.append({
                "floor_id": f"{building_id}-FL-B1",
                "building_id": building_id,
                "level_index": -1,
                "level_name": "Basement B1 (Underground Parking & Utilities)",
                "z_min": b_zmin,
                "z_max": b_zmax,
                "is_underground": True
            })

            property_volumes.append({
                "property_volume_id": b_vol_id,
                "building_id": building_id,
                "parent_parcel_id": parent_parcel_id,
                "floor_id": f"{building_id}-FL-B1",
                "unit_id": "UG-B1-PARK",
                "unit_name": "Basement Parking & Subsurface Utility Network",
                "footprint": footprint,
                "z_min": b_zmin,
                "z_max": b_zmax,
                "volume_m3": calculate_3d_volume_m3(footprint, b_zmin, b_zmax),
                "is_underground": True,
                "prototype_3d_id": b_ulpin,
                "confidence": "ASSUMED",
                "status": "VALID"
            })

        # 2. Above-Ground Floors
        current_z = ground_elevation
        for floor_idx in range(floor_count):
            f_height = floor_heights[floor_idx]
            f_zmin = round(current_z, 2)
            current_z += f_height
            if floor_idx == floor_count - 1:
                current_z = ground_elevation + height
            f_zmax = round(current_z, 2)

            floor_label = "Ground Level" if floor_idx == 0 else f"Level {floor_idx}"
            floor_id = f"{building_id}-FL-{floor_idx:02d}"

            floors.append({
                "floor_id": floor_id,
                "building_id": building_id,
                "level_index": floor_idx,
                "level_name": floor_label,
                "z_min": f_zmin,
                "z_max": f_zmax,
                "is_underground": False
            })

            # Subdivide floor into units
            for u in range(1, units_per_floor + 1):
                unit_code = f"U-{floor_idx:02d}0{u}"
                vol_id = f"{building_id}-VOL-{floor_idx:02d}0{u}"
                unit_ulpin = generate_prototype_3d_id(
                    country_code=country[:2].upper(),
                    city_code=city[:3].upper(),
                    building_ref=f"{building_id}-{unit_code}",
                    height=f_height,
                    floor_count=floor_idx + 1,
                    is_underground=False
                )

                property_volumes.append({
                    "property_volume_id": vol_id,
                    "building_id": building_id,
                    "parent_parcel_id": parent_parcel_id,
                    "floor_id": floor_id,
                    "unit_id": unit_code,
                    "unit_name": f"Unit {unit_code} ({floor_label})",
                    "footprint": footprint,
                    "z_min": f_zmin,
                    "z_max": f_zmax,
                    "volume_m3": round(calculate_3d_volume_m3(footprint, f_zmin, f_zmax) / units_per_floor, 2),
                    "is_underground": False,
                    "prototype_3d_id": unit_ulpin,
                    "confidence": confidence,
                    "status": "VALID"
                })

        return {
            "building_id": building_id,
            "floors": floors,
            "property_volumes": property_volumes,
            "total_floors": len(floors),
            "total_volumes": len(property_volumes),
            "total_volume_m3": sum(v["volume_m3"] for v in property_volumes)
        }


# Alias for backward compatibility
VerticalSlicer = VerticalPropertySlicer
