import pytest

from photogrammetry.profiles import (PROFILE_ORDER, PROFILES, detect_local_hardware, get_profile,
                                     recommend_profile, worker_hardware)

KNOWN_ODM_OPTIONS = {
    "3d-tiles", "auto-boundary", "dem-resolution", "dsm", "dtm", "feature-quality", "matcher-neighbors",
    "mesh-octree-depth", "mesh-size", "optimize-disk-space", "orthophoto-resolution", "pc-classify",
    "pc-las", "pc-quality", "skip-3dmodel", "skip-report",
}


def test_every_profile_uses_real_odm_options_and_keeps_dems():
    for p in PROFILES.values():
        assert set(p.odm_options) <= KNOWN_ODM_OPTIONS, p.id
        assert p.odm_options["dsm"] and p.odm_options["dtm"], "extractor needs DSM and DTM"


def test_profiles_get_heavier_in_order():
    needs = [PROFILES[pid].estimate_memory_gb(100) for pid in PROFILE_ORDER]
    assert needs == sorted(needs)
    assert len(set(needs)) == len(needs)


def test_unknown_profile():
    with pytest.raises(KeyError, match="lite"):
        get_profile("insane")
    assert get_profile(None).id == "standard"


def test_options_list_applies_overrides():
    opts = {o["name"]: o["value"] for o in get_profile("lite").options_list({"dem-resolution": 15})}
    assert opts["dem-resolution"] == 15


@pytest.mark.parametrize("mem,cores,images,expected", [
    (8, 4, 80, "standard"),
    (4, 2, 80, "lite"),
    (16, 8, 87, "high"),
    (64, 16, 150, "ultra"),
    (16, 8, 400, "lite"),       # ODM guide: ~16 GB covers ~250 photos at default quality
])
def test_recommendation(mem, cores, images, expected):
    assert recommend_profile(images, mem, cores)["recommended"] == expected


def test_nothing_fits_falls_back_to_lite_and_says_so():
    rec = recommend_profile(5000, 4, 2)
    assert rec["recommended"] == "lite" and rec["fits_any"] is False
    assert any("RAM" in n for v in rec["profiles"] for n in v["notes"])


def test_ultra_without_gpu_is_flagged_slow():
    rec = recommend_profile(50, 128, 32, has_gpu=False)
    ultra = next(v for v in rec["profiles"] if v["id"] == "ultra")
    assert ultra["fits"] and any("GPU" in n for n in ultra["notes"])


def test_hardware_shapes():
    hw = detect_local_hardware()
    assert hw["cpu_cores"] >= 1 and hw["total_memory_gb"] > 0
    w = worker_hardware({"cpuCores": 8, "totalMemory": 16 * 1024 ** 3, "availableMemory": 4 * 1024 ** 3})
    assert w["total_memory_gb"] == 16.0 and w["cpu_cores"] == 8
    assert worker_hardware(None) == {}


def test_cli_auto_profile_uses_worker_capacity(tmp_path):
    from PIL import Image
    from photogrammetry.run_survey import choose_profile, photo_megapixels

    images = []
    for i in range(80):
        p = tmp_path / f"IMG_{i}.JPG"
        if i == 0:
            Image.new("RGB", (4000, 3000)).save(p)
        else:
            p.write_bytes(b"")
        images.append(p)
    assert photo_megapixels(images) == pytest.approx(12.0)
    small = {"online": True, "info": {"totalMemory": 4 * 1024 ** 3, "cpuCores": 2}}
    big = {"online": True, "info": {"totalMemory": 32 * 1024 ** 3, "cpuCores": 16}}
    assert choose_profile("auto", small, images).id == "lite"
    assert choose_profile("auto", big, images).id == "high"
    assert choose_profile("ultra", small, images).id == "ultra"      # explicit choice always wins


def test_busy_worker_warns_but_still_fits():
    rec = recommend_profile(87, 16, 8, available_memory_gb=3.0)
    std = next(v for v in rec["profiles"] if v["id"] == "standard")
    assert std["fits"] and any("free right now" in n for n in std["notes"])
