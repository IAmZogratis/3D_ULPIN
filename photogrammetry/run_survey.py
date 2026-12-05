"""
Run a real drone survey end to end.

    python -m photogrammetry.run_survey --images path/to/photos --out runs/toledo --city toledo \
        [--profile auto|lite|standard|high|ultra]

Steps: upload photos to NodeODM -> SfM/MVS -> download orthophoto/DSM/DTM ->
extract buildings -> slice floors -> validate -> write buildings.json and
buildings.geojson.

Re-use an existing ODM run (skips processing) with --odm-dir pointing at a folder
that holds odm_dem/dsm.tif, odm_dem/dtm.tif and odm_orthophoto/odm_orthophoto.tif.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from photogrammetry.geometry.building_extraction import ExtractionParams
from photogrammetry.ingestion.odm_client import ODMClient, find_images
from photogrammetry.preflight import analyse as analyse_survey, summary_lines
from photogrammetry.pipeline import process_products, products_from_dir, survey_fingerprint
from photogrammetry.profiles import (PROFILE_ORDER, ProcessingProfile, detect_local_hardware, get_profile,
                                     recommend_profile, worker_hardware)

log = logging.getLogger("run_survey")


def photo_megapixels(images: List[Path]) -> float:
    """Megapixels of the first readable photo (surveys use one camera)."""
    from PIL import Image
    for img in images:
        try:
            with Image.open(img) as im:
                return im.width * im.height / 1e6
        except OSError:
            continue
    return 12.0


def choose_profile(requested: str, health: Dict[str, Any], images: List[Path]) -> ProcessingProfile:
    if requested != "auto":
        return get_profile(requested)
    hw = worker_hardware(health.get("info"))
    rec = recommend_profile(len(images), hw.get("total_memory_gb", 0.0), hw.get("cpu_cores", 1),
                            photo_megapixels(images), has_gpu=detect_local_hardware()["cuda_capable"])
    for v in rec["profiles"]:
        log.info("  %-8s %-4s ~%5.1f GB  %s", v["id"], "ok" if v["fits"] else "no", v["estimated_memory_gb"],
                 "; ".join(v["notes"]))
    if not rec["fits_any"]:
        log.warning("No profile fits this worker comfortably; trying lite anyway")
    return get_profile(rec["recommended"])


def run_odm(client: ODMClient, images: List[Path], out_dir: Path, name: str,
            profile: ProcessingProfile) -> Dict[str, Path]:
    health = client.check_health()
    if not health["online"]:
        raise SystemExit(f"NodeODM is not reachable: {health['error']}\n"
                         "Start it with: docker compose up -d nodeodm   (or nodeodm-gpu)")
    options = profile.options_list()
    log.info("profile %s: %s", profile.id, profile.summary)
    uuid = client.create_task(images, options=options, name=name,
                              on_upload=lambda done, total: log.info("uploaded %d/%d", done, total))
    log.info("NodeODM task %s started", uuid)
    (out_dir / "odm_task.json").write_text(json.dumps({"uuid": uuid, "options": options,
                                                       "profile": profile.id}, indent=2))

    last = [-1.0]

    def progress(info):
        if info.progress - last[0] >= 5 or info.finished:
            last[0] = info.progress
            log.info("ODM %s %.0f%%", info.status, info.progress)

    info = client.wait_for_completion(uuid, poll_s=10, on_progress=progress)
    log.info("ODM finished in %.1f min", info.processing_time_ms / 60000)
    return client.download_products(uuid, out_dir / "odm")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--images", type=Path, help="folder of drone photos")
    src.add_argument("--odm-dir", type=Path, help="existing ODM output folder (skip processing)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--city", default="survey")
    ap.add_argument("--country", default="IN", help="ISO 3166 alpha-2 code used in identifiers")
    ap.add_argument("--node", default=None, help="NodeODM URL (default $NODEODM_URL or localhost:3000)")
    ap.add_argument("--profile", default="auto", choices=["auto", *PROFILE_ORDER],
                    help="processing quality; 'auto' picks the best one the worker can handle")
    ap.add_argument("--min-height", type=float, default=None, help="metres above ground (default 2.5)")
    ap.add_argument("--min-area", type=float, default=None, help="square metres (default 30)")
    ap.add_argument("--debug", action="store_true", help="write intermediate masks as GeoTIFFs")
    ap.add_argument("--skip-preflight", action="store_true",
                    help="process even when the photo check finds blocking problems")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", datefmt="%H:%M:%S")
    args.out.mkdir(parents=True, exist_ok=True)

    odm_meta: Dict[str, Any] = {}
    if args.images:
        images = find_images(args.images)
        if not images:
            raise SystemExit(f"No images in {args.images}")
        report = analyse_survey(args.images)
        log.info("preflight:")
        for line in summary_lines(report):
            log.info("  %s", line)
        if not report["ok"] and not args.skip_preflight:
            raise SystemExit("Preflight failed (use --skip-preflight to run anyway)")
        survey_id = survey_fingerprint(images)
        client = ODMClient(args.node) if args.node else ODMClient()
        health = client.check_health()
        odm_meta["engine_version"] = health.get("info", {}).get("engineVersion")
        profile = choose_profile(args.profile, health, images) if health["online"] else get_profile("standard")
        products = run_odm(client, images, args.out, f"{args.city}-{survey_id}", profile)
        odm_meta.update(json.loads((args.out / "odm_task.json").read_text()))
    else:
        try:
            products = products_from_dir(args.odm_dir)
        except FileNotFoundError as exc:
            raise SystemExit(str(exc))
        survey_id = hashlib.sha256(str(args.odm_dir.resolve()).encode()).hexdigest()[:10].upper()

    tuned = dict(get_profile(odm_meta.get("profile") or "standard").extraction)
    if args.min_height is not None:
        tuned["min_height_m"] = args.min_height
    if args.min_area is not None:
        tuned["min_area_m2"] = args.min_area
    params = ExtractionParams(**tuned)
    result = process_products(products, args.out, survey_id, args.city, args.country, params,
                              odm_meta, debug=args.debug)
    records = result["buildings"]

    log.info("%d buildings -> %s", len(records), args.out / "buildings.geojson")
    for r in records:
        log.info("  %s  %6.0f m2  h=%5.1f m  floors~%d  conf=%.2f  %s", r["building_id"], r["area_m2"],
                 r["height"], r["estimated_floors"], r["confidence"], r["validation"]["overall_status"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
