"""
Building extraction from photogrammetry rasters.

Input: the DSM (surface: roofs, trees, ground), the DTM (bare ground) and the
orthophoto that OpenDroneMap produces for a drone survey.

Method:
1. nDSM = DSM - DTM gives the height of every pixel above the ground.
2. A pixel is a building candidate when it stands at least `min_height_m` above
   the ground, is not vegetation, and its surface is smooth (roofs are planar,
   tree crowns are rough).
3. Candidates are cleaned with morphology, split into connected components and
   small blobs are dropped.
4. Each component becomes a footprint polygon (projected CRS, simplified), with
   ground elevation from the DTM and roof height from robust nDSM percentiles.

Everything here is measured from the survey, but it is still *derived*
geometry: footprints are roof outlines (eaves overhang walls), and floor counts
are inferred from height. Nothing here is a legal boundary.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from scipy import ndimage

try:
    import rasterio
    from rasterio import features
    from rasterio.enums import Resampling
    from rasterio.warp import reproject
except ImportError as exc:  # pragma: no cover - surfaced at call time
    rasterio = None
    _RASTERIO_ERROR = exc

from pyproj import Transformer
from shapely.geometry import Polygon, shape
from shapely.ops import transform as shapely_transform


@dataclass
class ExtractionParams:
    min_height_m: float = 2.5          # lower than this is ground clutter (cars, walls, shrubs)
    min_area_m2: float = 30.0          # smallest structure kept
    max_area_m2: float = 50_000.0      # guards against a whole mis-modelled terrain patch
    vegetation_exg: float = 0.05       # excess-green threshold (chromatic coordinates)
    roughness_m: float = 0.9           # local DSM roughness above this looks like a tree crown
    simplify_m: float = 0.6            # Douglas-Peucker tolerance for footprints
    opening_iterations: int = 2        # morphology cleanup of the mask
    typical_floor_height_m: float = 3.0
    ground_floor_height_m: float = 4.0
    # Point-cloud canopy test (used when ODM's georeferenced point cloud is given).
    # Height spread of the non-ground points in each cell: a roof's points lie on a
    # surface (spread < ~0.3 m even on steep roofs), a tree's fill its crown.
    spread_cell_m: float = 1.0
    canopy_spread_m: float = 0.5       # cell looks like canopy above this
    canopy_strong_m: float = 1.0       # cell is certainly canopy: never part of a building
    max_canopy_fraction: float = 0.2   # drop detections with more canopy cells than this
    # Orthophoto texture (local grey-level std, 0-255 scale, ~0.5 m window after
    # removing the ~2 m mean): roofs are even, tree crowns are full of leaf/shadow
    # detail. Only used when an orthophoto is given.
    texture_seed_max: float = 12.0     # roof seeds must be smoother than this
    texture_strong: float = 24.0       # pixels this busy are never part of a building
    max_texture_median: float = 14.0   # drop detections whose median texture is higher
    min_rectangularity: float = 0.35   # area / minimum rotated rectangle; buildings measured >= 0.45
    max_edge_nodata: float = 0.2       # drop blobs whose surroundings are mostly outside the survey


@dataclass
class ExtractedBuilding:
    index: int
    footprint_lonlat: List[List[float]]        # unclosed ring, [lon, lat]
    footprint_projected: List[List[float]]     # unclosed ring, raster CRS units (metres)
    crs: str
    area_m2: float
    perimeter_m: float
    centroid_lonlat: Tuple[float, float]
    ground_elevation_m: float
    roof_elevation_m: float                    # p90 of the DSM inside the footprint
    height_m: float                            # p90 of nDSM
    median_height_m: float
    estimated_floors: int
    roof_roughness_m: float
    pixel_count: int
    valid_fraction: float
    confidence: float                          # 0..1, how building-like the blob is
    canopy_fraction: Optional[float] = None    # share of point-cloud cells that look like canopy
    texture_median: Optional[float] = None     # orthophoto texture inside the footprint
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "footprint": self.footprint_lonlat,
            "footprint_projected": self.footprint_projected,
            "crs": self.crs,
            "area_m2": round(self.area_m2, 1),
            "perimeter_m": round(self.perimeter_m, 1),
            "centroid": [round(self.centroid_lonlat[0], 7), round(self.centroid_lonlat[1], 7)],
            "ground_elevation": round(self.ground_elevation_m, 2),
            "roof_elevation": round(self.roof_elevation_m, 2),
            "height": round(self.height_m, 2),
            "median_height": round(self.median_height_m, 2),
            "estimated_floors": self.estimated_floors,
            "roof_roughness_m": round(self.roof_roughness_m, 2),
            "pixel_count": self.pixel_count,
            "valid_fraction": round(self.valid_fraction, 3),
            "confidence": round(self.confidence, 2),
            "canopy_fraction": None if self.canopy_fraction is None else round(self.canopy_fraction, 2),
            "texture_median": None if self.texture_median is None else round(self.texture_median, 1),
            "notes": self.notes,
        }


def _require_rasterio() -> None:
    if rasterio is None:
        raise ImportError("rasterio is required for building extraction: pip install rasterio") from _RASTERIO_ERROR


def _read_band(path: Path) -> Tuple[np.ndarray, Any]:
    with rasterio.open(path) as src:
        band = src.read(1, masked=True).astype("float64")
        return band.filled(np.nan), src.profile


def _resample_to(path: Path, profile: Dict[str, Any], bands: Optional[List[int]] = None,
                 resampling=None) -> np.ndarray:
    """Read `path` resampled onto the grid described by `profile`."""
    with rasterio.open(path) as src:
        bands = bands or [1]
        out = np.full((len(bands), profile["height"], profile["width"]), np.nan, dtype="float64")
        for i, b in enumerate(bands):
            reproject(
                source=rasterio.band(src, b),
                destination=out[i],
                src_transform=src.transform,
                src_crs=src.crs,
                src_nodata=src.nodata,
                dst_transform=profile["transform"],
                dst_crs=profile["crs"],
                dst_nodata=np.nan,
                resampling=resampling or Resampling.bilinear,
            )
        return out


def _vegetation_mask(rgb: np.ndarray, threshold: float) -> np.ndarray:
    """Excess-green index on chromatic coordinates. Misses autumn foliage, which the
    roughness test catches instead."""
    r, g, b = rgb[0], rgb[1], rgb[2]
    total = r + g + b
    with np.errstate(invalid="ignore", divide="ignore"):
        rn, gn, bn = r / total, g / total, b / total
        exg = 2 * gn - rn - bn
    return np.nan_to_num(exg, nan=0.0) > threshold


def _texture(rgb: np.ndarray, pixel_m: float) -> np.ndarray:
    """Local grey-level variation: std over ~0.5 m of the image minus its ~2 m mean."""
    grey = np.nanmean(rgb, axis=0)
    nan = np.isnan(grey)
    grey = np.where(nan, np.nanmedian(grey) if (~nan).any() else 0.0, grey)
    big = max(3, int(round(2.0 / pixel_m)) | 1)
    small = max(3, int(round(0.5 / pixel_m)) | 1)
    detail = grey - ndimage.uniform_filter(grey, size=big)
    tex = np.sqrt(np.maximum(ndimage.uniform_filter(detail * detail, size=small), 0.0))
    tex[nan] = np.nan
    return tex


def _roughness(dsm: np.ndarray, pixel_m: float) -> np.ndarray:
    """Local surface roughness: std-dev of the residual after removing a local
    mean, over a ~1.5 m window. A sloped planar roof has a low residual; a tree
    crown has a high one."""
    filled = np.where(np.isnan(dsm), np.nanmedian(dsm), dsm)
    win = max(3, int(round(1.5 / pixel_m)) | 1)
    smooth = ndimage.uniform_filter(filled, size=win)
    resid = filled - smooth
    var = ndimage.uniform_filter(resid ** 2, size=win)
    return np.sqrt(np.maximum(var, 0.0))


def point_spread_grid(point_cloud_path: str | Path, profile: Dict[str, Any], cell_m: float,
                      min_points: int = 4, chunk: int = 5_000_000) -> Optional[np.ndarray]:
    """Per-pixel height spread (std of z) of non-ground points, on the DSM grid.

    Points are binned into `cell_m` cells (DSM pixels are too small for the point
    spacing), then each DSM pixel takes its cell's value. Cells with fewer than
    `min_points` points are NaN. Returns None if laspy is missing or the cloud
    does not overlap the DSM.
    """
    try:
        import laspy
    except ImportError:
        return None
    t = profile["transform"]
    height, width = profile["height"], profile["width"]
    pixel_m = abs(t.a)
    rows_c = int(np.ceil(height * pixel_m / cell_m))
    cols_c = int(np.ceil(width * pixel_m / cell_m))
    n = np.zeros(rows_c * cols_c)
    s1 = np.zeros(rows_c * cols_c)
    s2 = np.zeros(rows_c * cols_c)
    with laspy.open(str(point_cloud_path)) as reader:
        for pts in reader.chunk_iterator(chunk):
            x, y, z = np.asarray(pts.x), np.asarray(pts.y), np.asarray(pts.z)
            cls = np.asarray(pts.classification)
            keep = (cls != 2) & (cls != 7)          # drop ground and noise when classified
            col = np.floor((x - t.c) / cell_m).astype(np.int64)
            row = np.floor((t.f - y) / cell_m).astype(np.int64)
            keep &= (col >= 0) & (col < cols_c) & (row >= 0) & (row < rows_c)
            key = row[keep] * cols_c + col[keep]
            zk = z[keep]
            n += np.bincount(key, minlength=n.size)
            s1 += np.bincount(key, zk, minlength=n.size)
            s2 += np.bincount(key, zk * zk, minlength=n.size)
    if not n.any():
        return None
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = s1 / n
        spread = np.sqrt(np.maximum(s2 / n - mean * mean, 0.0))
    spread[n < min_points] = np.nan
    spread = spread.reshape(rows_c, cols_c)
    ri = np.minimum((np.arange(height) * pixel_m / cell_m).astype(int), rows_c - 1)
    ci = np.minimum((np.arange(width) * pixel_m / cell_m).astype(int), cols_c - 1)
    return spread[np.ix_(ri, ci)]


def extract_buildings(
    dsm_path: str | Path,
    dtm_path: str | Path,
    orthophoto_path: Optional[str | Path] = None,
    params: Optional[ExtractionParams] = None,
    debug_dir: Optional[str | Path] = None,
    point_cloud_path: Optional[str | Path] = None,
) -> Dict[str, Any]:
    """Find buildings in an ODM survey. Returns {"buildings": [...], "stats": {...}}."""
    _require_rasterio()
    p = params or ExtractionParams()
    dsm, profile = _read_band(Path(dsm_path))
    crs = profile["crs"]
    if crs is None or not crs.is_projected:
        raise ValueError(f"DSM must be in a projected CRS (ODM writes UTM); got {crs}")

    transform = profile["transform"]
    pixel_m = float(abs(transform.a))
    pixel_area = float(abs(transform.a * transform.e))

    dtm = _resample_to(Path(dtm_path), profile)[0]
    ndsm = dsm - dtm
    valid = ~np.isnan(ndsm)

    elevated = valid & (np.nan_to_num(ndsm, nan=0.0) >= p.min_height_m)
    rough_map = _roughness(dsm, pixel_m)
    rough = rough_map > p.roughness_m

    veg = np.zeros_like(elevated)
    texture = None
    if orthophoto_path:
        rgb = _resample_to(Path(orthophoto_path), profile, bands=[1, 2, 3], resampling=Resampling.average)
        veg = _vegetation_mask(rgb, p.vegetation_exg)
        texture = _texture(rgb, pixel_m)

    # Two passes. Roughness also fires along roof edges (a 6 m step is "rough"),
    # so it cannot cut pixels directly or every footprint shrinks by the filter
    # window. Instead: smooth, elevated, non-green cores are seeds; seeds big
    # enough to be a roof then grow back over the elevated non-green area they
    # touch. Tree crowns have no sizeable smooth core, so they never seed.
    # ODM smooths its DSM heavily, so DSM roughness misses most tree crowns.
    # The point cloud does not: where it is available, cells whose points spread
    # through a crown cannot seed a building, and strong canopy cannot be grown into.
    spread = None
    if point_cloud_path and Path(point_cloud_path).exists():
        spread = point_spread_grid(point_cloud_path, profile, p.spread_cell_m)
    canopy = np.zeros_like(elevated)
    strong_canopy = np.zeros_like(elevated)
    if spread is not None:
        canopy = np.nan_to_num(spread, nan=0.0) > p.canopy_spread_m
        strong_canopy = np.nan_to_num(spread, nan=0.0) > p.canopy_strong_m
    busy = np.zeros_like(elevated)
    very_busy = np.zeros_like(elevated)
    if texture is not None:
        busy = np.nan_to_num(texture, nan=0.0) > p.texture_seed_max
        very_busy = np.nan_to_num(texture, nan=0.0) > p.texture_strong

    struct = ndimage.generate_binary_structure(2, 1)
    allowed = ndimage.binary_opening(elevated & ~veg & ~strong_canopy & ~very_busy, structure=struct, iterations=1)
    seeds = ndimage.binary_opening(allowed & ~rough & ~canopy & ~busy, structure=struct,
                                   iterations=p.opening_iterations)
    seed_labels, n_seeds = ndimage.label(seeds)
    if n_seeds:
        seed_sizes = ndimage.sum(seeds, seed_labels, index=np.arange(1, n_seeds + 1))
        keep = np.zeros(n_seeds + 1, dtype=bool)
        keep[1:] = seed_sizes * pixel_area >= p.min_area_m2 * 0.25
        seeds = keep[seed_labels]
    mask = ndimage.binary_propagation(seeds, structure=struct, mask=allowed)
    mask = ndimage.binary_closing(mask, structure=struct, iterations=p.opening_iterations)
    mask = ndimage.binary_fill_holes(mask)

    labels, n_labels = ndimage.label(mask)
    to_wgs84 = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)

    if debug_dir:
        _write_debug(Path(debug_dir), profile, ndsm=ndsm, mask=mask.astype("uint8"),
                     veg=veg.astype("uint8"), rough=rough_map, labels=labels.astype("int32"))

    buildings: List[ExtractedBuilding] = []
    rejected_canopy = 0
    rejected_texture = 0
    rejected_shape = 0
    rejected_edge = 0
    min_px = p.min_area_m2 / pixel_area
    sizes = ndimage.sum(np.ones_like(labels), labels, index=np.arange(1, n_labels + 1))
    for label_id, size in enumerate(sizes, start=1):
        if size < min_px or size * pixel_area > p.max_area_m2:
            continue
        comp = labels == label_id

        polys = [shape(geom) for geom, val in features.shapes(comp.astype("uint8"), mask=comp,
                                                               transform=transform) if val == 1]
        if not polys:
            continue
        poly = max(polys, key=lambda g: g.area)
        poly = Polygon(poly.exterior).simplify(p.simplify_m, preserve_topology=True)
        if not poly.is_valid or poly.area < p.min_area_m2:
            continue
        texture_median = None
        if texture is not None:
            tex = texture[comp]
            tex = tex[~np.isnan(tex)]
            if tex.size:
                texture_median = float(np.median(tex))
                if texture_median > p.max_texture_median:
                    rejected_texture += 1
                    continue
        rectangularity = poly.area / poly.minimum_rotated_rectangle.area
        if rectangularity < p.min_rectangularity:
            rejected_shape += 1
            continue
        # Survey edges reconstruct poorly (few overlapping photos): a blob whose
        # surroundings are mostly no-data is an edge artifact, not a building.
        edge_ring = ndimage.binary_dilation(comp, structure=struct, iterations=max(2, int(2.0 / pixel_m))) & ~comp
        if edge_ring.any() and (~valid[edge_ring]).mean() > p.max_edge_nodata:
            rejected_edge += 1
            continue
        canopy_fraction = None
        if spread is not None:
            measured = comp & ~np.isnan(spread)
            if measured.any():
                canopy_fraction = float(canopy[measured].mean())
                if canopy_fraction > p.max_canopy_fraction:
                    rejected_canopy += 1
                    continue

        comp_ndsm = ndsm[comp]
        comp_ndsm = comp_ndsm[~np.isnan(comp_ndsm)]
        comp_dsm = dsm[comp]
        comp_dsm = comp_dsm[~np.isnan(comp_dsm)]
        if comp_ndsm.size == 0:
            continue

        # Ground: DTM in a ring just outside the footprint is more trustworthy than
        # the DTM under the roof, which ODM interpolates.
        ring = ndimage.binary_dilation(comp, structure=struct, iterations=max(2, int(2.0 / pixel_m))) & ~comp
        ring_dtm = dtm[ring]
        ring_dtm = ring_dtm[~np.isnan(ring_dtm)]
        ground = float(np.median(ring_dtm)) if ring_dtm.size else float(np.nanmedian(dtm[comp]))

        height_p90 = float(np.percentile(comp_ndsm, 90))
        median_h = float(np.median(comp_ndsm))
        roof_z = float(np.percentile(comp_dsm, 90))
        roughness = float(np.nanmedian(rough_map[comp]))
        valid_frac = float(np.count_nonzero(valid[comp]) / comp.sum())

        if height_p90 <= p.ground_floor_height_m:
            floors = 1
        else:
            floors = 1 + int(round((height_p90 - p.ground_floor_height_m) / p.typical_floor_height_m))

        compactness = 4 * np.pi * poly.area / (poly.length ** 2) if poly.length else 0.0
        # Surface evidence: point-cloud canopy share when available (reliable),
        # otherwise the DSM roughness (weak on ODM's smoothed DSM).
        if canopy_fraction is not None:
            surface = 1.0 - min(1.0, canopy_fraction / max(p.max_canopy_fraction, 1e-6))
        else:
            surface = 1.0 - min(1.0, roughness / p.roughness_m)
        confidence = float(np.clip(
            0.35 * min(1.0, compactness / 0.6) + 0.35 * surface + 0.30 * valid_frac, 0.0, 1.0))

        notes = ["Footprint is the roof outline seen from above; walls may sit inside eaves."]
        if floors > 1:
            notes.append(f"Floor count inferred from height ({height_p90:.1f} m), not from plans.")
        if compactness < 0.3:
            notes.append("Irregular outline: may include attached trees or merged structures.")
        if canopy_fraction is not None and canopy_fraction > 0.15:
            notes.append(f"{canopy_fraction:.0%} of the footprint looks like tree canopy in the point "
                         "cloud: overhanging trees may inflate the outline or height.")

        projected = [[round(x, 3), round(y, 3)] for x, y in list(poly.exterior.coords)[:-1]]
        lonlat_poly = shapely_transform(lambda x, y, z=None: to_wgs84.transform(x, y), poly)
        lonlat = [[round(x, 7), round(y, 7)] for x, y in list(lonlat_poly.exterior.coords)[:-1]]
        c = lonlat_poly.centroid

        buildings.append(ExtractedBuilding(
            index=len(buildings),
            footprint_lonlat=lonlat,
            footprint_projected=projected,
            crs=crs.to_string(),
            area_m2=float(poly.area),
            perimeter_m=float(poly.length),
            centroid_lonlat=(float(c.x), float(c.y)),
            ground_elevation_m=ground,
            roof_elevation_m=roof_z,
            height_m=height_p90,
            median_height_m=median_h,
            estimated_floors=floors,
            roof_roughness_m=roughness,
            pixel_count=int(comp.sum()),
            valid_fraction=valid_frac,
            confidence=confidence,
            canopy_fraction=canopy_fraction,
            texture_median=texture_median,
            notes=notes,
        ))

    buildings.sort(key=lambda b: b.area_m2, reverse=True)
    for i, b in enumerate(buildings):
        b.index = i

    return {
        "buildings": [b.to_dict() for b in buildings],
        "stats": {
            "crs": crs.to_string(),
            "pixel_size_m": round(pixel_m, 3),
            "raster_shape": [int(profile["height"]), int(profile["width"])],
            "valid_fraction": round(float(valid.mean()), 3),
            "elevated_fraction": round(float(elevated.mean()), 4),
            "vegetation_fraction": round(float(veg.mean()), 4),
            "candidate_components": int(n_labels),
            "buildings_found": len(buildings),
            "point_cloud_used": spread is not None,
            "rejected_as_canopy": rejected_canopy,
            "rejected_as_textured": rejected_texture,
            "rejected_as_irregular": rejected_shape,
            "rejected_at_survey_edge": rejected_edge,
            "params": p.__dict__,
        },
    }


def _write_debug(folder: Path, profile: Dict[str, Any], **layers: np.ndarray) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, arr in layers.items():
        prof = dict(profile, count=1, dtype=arr.dtype.name, nodata=None, compress="deflate")
        prof.pop("blockxsize", None)
        prof.pop("blockysize", None)
        prof["tiled"] = False
        with rasterio.open(folder / f"{name}.tif", "w", **prof) as dst:
            dst.write(arr, 1)
