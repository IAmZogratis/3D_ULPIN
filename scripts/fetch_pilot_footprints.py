"""
Attach real building outlines from Overture Maps to the pilot buildings.

    pip install overturemaps            # data-prep only, not an API dependency
    python scripts/fetch_pilot_footprints.py [--workers 6]

For each pilot building in services/api/store.py, downloads Overture buildings in
a ~120 m box around its point and keeps the polygon that contains the point, or
the nearest one within MAX_DISTANCE_M. Buildings with no such polygon get no
footprint rather than a guess. Output: data/real/pilot_footprints_overture.geojson
(one feature per matched building, with the Overture id, the upstream sources
and their licences, and how the match was made).
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from shapely.geometry import Point, mapping, shape

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from services.api.store import BUILDINGS_DB  # noqa: E402

OUT = REPO / "data" / "real" / "pilot_footprints_overture.geojson"
HALF_BOX_DEG = 0.0006          # ~65 m each way
MAX_DISTANCE_M = 15.0


def metres(lat: float, a: Point, b: Point) -> float:
    kx = 111_320 * math.cos(math.radians(lat))
    return math.hypot((a.x - b.x) * kx, (a.y - b.y) * 110_540)


def fetch(cli: str, b: dict, tmp: Path, attempts: int = 5) -> dict:
    lon, lat = b["lon"], b["lat"]
    bbox = f"{lon - HALF_BOX_DEG},{lat - HALF_BOX_DEG},{lon + HALF_BOX_DEG},{lat + HALF_BOX_DEG}"
    out = tmp / f"{b['building_id']}.geojson"
    for attempt in range(attempts):
        try:
            proc = subprocess.run([cli, "download", f"--bbox={bbox}", "-f", "geojson", "--type=building",
                                   "-o", str(out)], capture_output=True, text=True, timeout=180)
        except subprocess.TimeoutExpired:
            return {"building_id": b["building_id"], "error": "Overture query timed out"}
        if proc.returncode == 0 and out.exists():
            break
        if "429" not in proc.stderr and "Too Many Requests" not in proc.stderr:
            return {"building_id": b["building_id"], "error": proc.stderr[-300:]}
        time.sleep(30 * (attempt + 1))            # the STAC catalogue rate-limits bursts
    else:
        return {"building_id": b["building_id"], "error": "rate-limited by the Overture catalogue (HTTP 429)"}
    pt = Point(lon, lat)
    best = None
    for f in json.loads(out.read_text()).get("features", []):
        geom = shape(f["geometry"])
        if geom.geom_type == "MultiPolygon":
            geom = max(geom.geoms, key=lambda g: g.area)
        if geom.geom_type != "Polygon":
            continue
        if geom.contains(pt):
            cand = (0.0, "contains", geom, f)
        else:
            d = metres(lat, pt, geom.exterior.interpolate(geom.exterior.project(pt)))
            if d > MAX_DISTANCE_M:
                continue
            cand = (d, "nearest", geom, f)
        # prefer containment, then distance, then the larger outline (main building, not an annex)
        if best is None or (cand[0], -cand[2].area) < (best[0], -best[2].area):
            best = cand
    if best is None:
        return {"building_id": b["building_id"], "error": "no Overture building contains or is near the point"}
    d, how, geom, f = best
    props = f.get("properties", {})
    return {
        "type": "Feature",
        "geometry": mapping(geom),
        "properties": {
            "building_id": b["building_id"],
            "name": b.get("name"),
            "match": how,
            "distance_m": round(d, 1),
            "overture_id": props.get("id") or f.get("id"),
            "sources": props.get("sources"),
            "height_m": props.get("height"),
            "num_floors": props.get("num_floors"),
            "data_provenance": "REAL",
            "attribution": "© OpenStreetMap contributors, Overture Maps Foundation and the listed sources",
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workers", type=int, default=2)
    args = ap.parse_args()
    cli = shutil.which("overturemaps")
    if not cli:
        raise SystemExit("overturemaps CLI not found: pip install overturemaps")
    previous = json.loads(OUT.read_text())["features"] if OUT.exists() else []
    done = {f["properties"]["building_id"] for f in previous}
    buildings = [b for bs in BUILDINGS_DB.values() for b in bs
                 if "lat" in b and "lon" in b and b["building_id"] not in done]
    with tempfile.TemporaryDirectory() as tmpdir, ThreadPoolExecutor(args.workers) as pool:
        results = list(pool.map(lambda b: fetch(cli, b, Path(tmpdir)), buildings))
    feats = previous + [r for r in results if r.get("type") == "Feature"]
    feats.sort(key=lambda f: f["properties"]["building_id"])
    misses = [r for r in results if r.get("type") != "Feature"]
    OUT.write_text(json.dumps({
        "type": "FeatureCollection",
        "name": "pilot_footprints_overture",
        "generated": date.today().isoformat(),
        "method": f"Overture Maps buildings; polygon containing the pilot point, else nearest within {MAX_DISTANCE_M} m",
        "unmatched": [{"building_id": m["building_id"], "reason": m["error"][:200]} for m in misses],
        "features": feats,
    }, indent=1))
    print(f"{len(feats)} matched, {len(misses)} unmatched -> {OUT.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
