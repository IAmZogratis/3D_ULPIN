"""Preflight on generated JPEGs carrying real EXIF/GPS tags."""
import time

import pytest
from PIL import Image, ExifTags

from photogrammetry.ingestion.drone_exif import extract_metadata_from_file
from photogrammetry.jobs import JobManager
from photogrammetry.preflight import analyse, summary_lines
from photogrammetry.tests.test_jobs import FakeODM, _wait

M_PER_DEG_LAT = 110_540.0


def _dms(value):
    value = abs(value)
    d = int(value)
    m = int((value - d) * 60)
    s = round(((value - d) * 60 - m) * 60, 4)
    return (float(d), float(m), s)


def write_photo(path, lat=None, lon=None, alt=100.0, model="FC6310", focal=8.8, focal35=24,
                size=(400, 300), stamp="2026:01:01 10:00:00"):
    exif = Image.Exif()
    exif[0x010F] = "DJI"
    exif[0x0110] = model
    sub = exif.get_ifd(ExifTags.IFD.Exif)
    sub[0x920A] = focal
    sub[0xA405] = focal35
    sub[0x9003] = stamp
    if lat is not None:
        gps = exif.get_ifd(ExifTags.IFD.GPSInfo)
        gps[1] = "N" if lat >= 0 else "S"
        gps[2] = _dms(lat)
        gps[3] = "E" if lon >= 0 else "W"
        gps[4] = _dms(lon)
        gps[5] = b"\x00"
        gps[6] = alt
    Image.new("RGB", size, (90, 120, 90)).save(path, exif=exif)


def lawnmower(folder, rows=4, cols=6, spacing_m=20.0, line_m=30.0, gps=True, model="FC6310", start=(12.97, 77.59)):
    """Photos along `rows` flight lines, `spacing_m` apart along a line."""
    folder.mkdir(parents=True, exist_ok=True)
    lat0, lon0 = start
    kx = 111_320.0 * 0.974
    n = 0
    for r in range(rows):
        for c in range(cols):
            cc = c if r % 2 == 0 else cols - 1 - c
            lat = lat0 + (r * line_m) / M_PER_DEG_LAT
            lon = lon0 + (cc * spacing_m) / kx
            write_photo(folder / f"IMG_{n:04d}.JPG", lat if gps else None, lon if gps else None,
                        model=model, stamp=f"2026:01:01 10:{n // 60:02d}:{n % 60:02d}", size=(5472, 3648))
            n += 1
    return folder


def test_exif_reader_on_generated_photo(tmp_path):
    p = tmp_path / "a.jpg"
    write_photo(p, 12.9716, 77.5946, alt=120.0)
    m = extract_metadata_from_file(str(p))
    assert m.has_gps and m.latitude == pytest.approx(12.9716, abs=1e-6)
    assert m.longitude == pytest.approx(77.5946, abs=1e-6)
    assert m.focal_length_mm == pytest.approx(8.8) and m.focal_length_35mm == 24
    assert m.sensor_width_mm == pytest.approx(13.2, abs=0.6)      # 1-inch sensor
    assert m.altitude_agl == 120.0 and m.altitude_source == "exif"
    assert m.camera_model == "DJI FC6310"


def test_exif_reader_without_gps(tmp_path):
    p = tmp_path / "nogps.jpg"
    write_photo(p)
    m = extract_metadata_from_file(str(p))
    assert not m.has_gps and m.altitude_source == "assumed"


def test_good_survey_passes_with_estimates(tmp_path):
    report = analyse(lawnmower(tmp_path / "s"))
    s = report["stats"]
    assert report["ok"] and report["errors"] == []
    assert s["with_gps"] == 24 and s["photos"] == 24
    assert s["gsd_cm"] == pytest.approx(100 * 13.2 * 100 / (8.8 * 5472), rel=0.06)   # ~2.7 cm at 100 m
    assert s["overlap"]["photo_spacing_m"] == pytest.approx(20, rel=0.05)
    assert s["overlap"]["line_spacing_m"] == pytest.approx(30, rel=0.05)
    assert s["overlap"]["forward"] == pytest.approx(1 - 20 / 99.8, abs=0.02)   # 20 m steps, ~100 m footprint
    assert any("estimates" in w for w in report["warnings"])        # altitude from EXIF, not XMP
    assert summary_lines(report)[0].startswith("24/24 photos readable")


def test_no_gps_fails_unless_gcp_file(tmp_path):
    folder = lawnmower(tmp_path / "s", gps=False)
    report = analyse(folder)
    assert not report["ok"] and "no gcp_list.txt" in report["errors"][0]
    (folder / "gcp_list.txt").write_text("EPSG:4326\n")
    assert analyse(folder)["ok"]


def test_too_few_and_sparse_photos(tmp_path):
    few = tmp_path / "few"
    few.mkdir()
    for i in range(3):
        write_photo(few / f"{i}.jpg", 12.97 + i * 1e-4, 77.59)
    assert not analyse(few)["ok"]

    sparse = lawnmower(tmp_path / "sparse", spacing_m=60.0, line_m=200.0)
    warnings = " ".join(analyse(sparse)["warnings"])
    assert "Forward overlap" in warnings and "Side overlap" in warnings


def test_mixed_cameras_warn(tmp_path):
    folder = lawnmower(tmp_path / "s", rows=2)
    write_photo(folder / "other.jpg", 12.97, 77.59, model="L1D-20c")
    assert any("several cameras" in w for w in analyse(folder)["warnings"])


def test_job_stops_at_preflight_without_touching_odm(tmp_path, survey):
    fake = FakeODM(survey)
    mgr = JobManager(tmp_path / "runs", client_factory=fake, poll_s=0.01)     # real preflight
    folder = lawnmower(tmp_path / "upload", gps=False)
    files = [(p.name, open(p, "rb")) for p in sorted(folder.iterdir())]
    job = mgr.create_from_uploads(files, "no gps", "c")
    for _, fh in files:
        fh.close()
    mgr.start(job.id)
    job = _wait(mgr, job.id)
    assert job.status == "FAILED" and "preflight" in job.error
    assert job.preflight["stats"]["with_gps"] == 0
    assert fake.uploaded == []                     # nothing was sent to the worker


def test_job_records_preflight_and_continues(tmp_path, survey):
    fake = FakeODM(survey)
    mgr = JobManager(tmp_path / "runs", client_factory=fake, poll_s=0.01)
    folder = lawnmower(tmp_path / "upload")
    files = [(p.name, open(p, "rb")) for p in sorted(folder.iterdir())]
    job = mgr.create_from_uploads(files, "ok", "c")
    for _, fh in files:
        fh.close()
    start = time.time()
    mgr.start(job.id)
    job = _wait(mgr, job.id)
    assert job.status == "COMPLETED", job.error
    assert job.preflight["ok"] and job.preflight["stats"]["photos"] == 24
    assert time.time() - start < 10
