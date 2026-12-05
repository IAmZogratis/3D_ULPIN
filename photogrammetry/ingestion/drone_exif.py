"""
Drone EXIF and Telemetry Parser
Extracts GPS coordinates, altitude (MSL and AGL), gimbal angles,
and optical camera parameters for photogrammetric reconstruction.
"""
from dataclasses import dataclass, field
from typing import Optional, Dict, Any
from PIL import Image, ExifTags

@dataclass
class DroneImageMetadata:
    filename: str
    latitude: float
    longitude: float
    altitude_msl: float
    altitude_agl: float
    gimbal_pitch: float = -90.0  # -90 deg is nadir (straight down)
    gimbal_roll: float = 0.0
    gimbal_yaw: float = 0.0
    focal_length_mm: float = 8.8  # Typical 1-inch sensor drone lens (e.g. DJI Mavic 3E / Phantom 4 RTK)
    sensor_width_mm: float = 13.2
    image_width_px: int = 5472
    image_height_px: int = 3648
    camera_model: str = "DJI FC3411 / Survey Drone"
    timestamp: Optional[str] = None
    rtk_status: str = "FIXED"  # RTK Fix indicator: FIXED, FLOAT, SINGLE
    extra_tags: Dict[str, Any] = field(default_factory=dict)
    # Filled by extract_metadata_from_file from what the photo actually records:
    has_gps: bool = True
    focal_length_35mm: Optional[float] = None
    # "xmp-relative": DJI RelativeAltitude (height above take-off);
    # "exif": GPSAltitude only (MSL on most firmware, take-off-relative on old DJI firmware);
    # "assumed": not recorded.
    altitude_source: str = "assumed"
    gimbal_pitch_known: bool = False

    @property
    def gsd_cm_per_pixel(self) -> float:
        """
        Ground Sampling Distance (GSD) in cm/pixel:
        GSD = (flight_height_m * sensor_width_mm * 100) / (focal_length_mm * image_width_px)
        """
        if self.focal_length_mm <= 0 or self.image_width_px <= 0:
            return 5.0  # Safe default 5cm GSD
        return (self.altitude_agl * self.sensor_width_mm * 100.0) / (self.focal_length_mm * self.image_width_px)

    @property
    def footprint_width_m(self) -> float:
        """Ground footprint width covered by this photo at nadir."""
        return (self.gsd_cm_per_pixel * self.image_width_px) / 100.0

    @property
    def footprint_height_m(self) -> float:
        """Ground footprint height covered by this photo at nadir."""
        return (self.gsd_cm_per_pixel * self.image_height_px) / 100.0


def parse_dms_coordinate(dms_values, ref: str) -> float:
    """Convert degrees, minutes, seconds tuple to decimal degrees."""
    try:
        degrees = float(dms_values[0])
        minutes = float(dms_values[1])
        seconds = float(dms_values[2])
        dec = degrees + (minutes / 60.0) + (seconds / 3600.0)
        if ref.upper() in ['S', 'W']:
            dec = -dec
        return dec
    except Exception:
        return 0.0


_XMP_KEYS = ("RelativeAltitude", "AbsoluteAltitude", "GimbalPitchDegree", "GimbalRollDegree",
             "GimbalYawDegree", "FlightYawDegree", "RtkFlag")
_FULL_FRAME_DIAGONAL_MM = 43.27


def _num(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def read_dji_xmp(image_path: str, limit: int = 262144) -> Dict[str, float]:
    """DJI `drone-dji:` XMP values (attribute or element form) from the file head."""
    import re
    with open(image_path, "rb") as fh:
        head = fh.read(limit)
    out: Dict[str, float] = {}
    for key in _XMP_KEYS:
        m = (re.search(rb'drone-dji:' + key.encode() + rb'="([^"]+)"', head)
             or re.search(rb'<drone-dji:' + key.encode() + rb'>([^<]+)<', head))
        if m:
            v = _num(m.group(1).decode("ascii", "ignore").strip())
            if v is not None:
                out[key] = v
    return out


def sensor_width_from_35mm(focal_mm: Optional[float], focal_35mm: Optional[float],
                           width_px: int, height_px: int) -> Optional[float]:
    """Sensor width from the 35 mm-equivalent focal length (crop factor on the diagonal)."""
    if not focal_mm or not focal_35mm or width_px <= 0 or height_px <= 0:
        return None
    diagonal = _FULL_FRAME_DIAGONAL_MM * focal_mm / focal_35mm
    return diagonal * width_px / (width_px ** 2 + height_px ** 2) ** 0.5


def extract_metadata_from_file(image_path: str) -> DroneImageMetadata:
    """Camera, position and attitude of a drone photo from EXIF, GPS and DJI XMP.

    Fields the photo does not record keep the dataclass defaults and are flagged:
    `has_gps`, `altitude_source`, `gimbal_pitch_known`.
    """
    with Image.open(image_path) as img:
        width, height = img.size
        exif = img.getexif()
    sub = exif.get_ifd(ExifTags.IFD.Exif) if exif else {}
    gps_raw = exif.get_ifd(ExifTags.IFD.GPSInfo) if exif else {}
    gps = {ExifTags.GPSTAGS.get(k, k): v for k, v in gps_raw.items()}

    make = str(exif.get(0x010F, "") or "").strip("\x00 ")
    model = str(exif.get(0x0110, "") or "").strip("\x00 ")
    focal = _num(sub.get(0x920A))
    focal35 = _num(sub.get(0xA405))
    timestamp = sub.get(0x9003) or exif.get(0x0132)

    lat = lon = 0.0
    has_gps = False
    if "GPSLatitude" in gps and "GPSLongitude" in gps:
        lat = parse_dms_coordinate(gps["GPSLatitude"], str(gps.get("GPSLatitudeRef", "N")))
        lon = parse_dms_coordinate(gps["GPSLongitude"], str(gps.get("GPSLongitudeRef", "E")))
        has_gps = not (lat == 0.0 and lon == 0.0)

    alt = _num(gps.get("GPSAltitude"))
    ref = gps.get("GPSAltitudeRef")
    if alt is not None and ref in (1, b"\x01"):
        alt = -alt

    xmp = read_dji_xmp(image_path)
    meta = DroneImageMetadata(
        filename=image_path.replace("\\", "/").split("/")[-1],
        latitude=lat,
        longitude=lon,
        altitude_msl=xmp.get("AbsoluteAltitude", alt if alt is not None else 0.0),
        altitude_agl=xmp.get("RelativeAltitude", alt if alt is not None else 0.0),
        gimbal_pitch=xmp.get("GimbalPitchDegree", -90.0),
        gimbal_roll=xmp.get("GimbalRollDegree", 0.0),
        gimbal_yaw=xmp.get("GimbalYawDegree", xmp.get("FlightYawDegree", 0.0)),
        focal_length_mm=focal or 0.0,
        sensor_width_mm=sensor_width_from_35mm(focal, focal35, width, height) or 0.0,
        image_width_px=width,
        image_height_px=height,
        camera_model=" ".join(x for x in (make, model) if x) or "unknown camera",
        timestamp=str(timestamp) if timestamp else None,
        rtk_status={50: "FIXED", 34: "FLOAT", 16: "SINGLE"}.get(int(xmp["RtkFlag"]), "UNKNOWN")
        if "RtkFlag" in xmp else "NONE",
        has_gps=has_gps,
        focal_length_35mm=focal35,
        altitude_source="xmp-relative" if "RelativeAltitude" in xmp else ("exif" if alt is not None else "assumed"),
        gimbal_pitch_known="GimbalPitchDegree" in xmp,
    )
    return meta
