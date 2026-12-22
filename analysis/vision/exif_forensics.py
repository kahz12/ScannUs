"""
analysis/vision/exif_forensics.py — Pure-Python Tier 1 EXIF & GPS forensic
extraction using ``exifread`` (included in core ``pyproject.toml`` dependencies).
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from typing import Any

from core import state
from core.findings import get_hub
from core.logging_setup import get_logger

_log = get_logger(__name__)

_KEEP_EXIF_KEYS = (
    "Image Make",
    "Image Model",
    "Image Software",
    "Image Artist",
    "Image Copyright",
    "Image ImageDescription",
    "Image DateTime",
    "EXIF DateTimeOriginal",
    "EXIF DateTimeDigitized",
    "EXIF LensModel",
    "EXIF BodySerialNumber",
    "EXIF CameraOwnerName",
    "GPS GPSAltitude",
    "GPS GPSDate",
)


def _ratio_to_float(val: Any) -> float | None:
    """Convert an ``exifread.utils.Ratio`` or numeric value to float."""
    if hasattr(val, "num") and hasattr(val, "den"):
        den = float(val.den)
        if den == 0.0:
            return None
        out = float(val.num) / den
    else:
        try:
            out = float(val)
        except (TypeError, ValueError):
            return None
    return out if math.isfinite(out) else None


def _dms_to_decimal(dms_tag: Any, ref_tag: Any) -> float | None:
    """Convert EXIF DMS tag + hemisphere ref (N/S/E/W) into signed decimal degrees."""
    values = getattr(dms_tag, "values", dms_tag)
    if not isinstance(values, (list, tuple)) or len(values) < 3:
        return None
    deg = _ratio_to_float(values[0])
    mins = _ratio_to_float(values[1])
    secs = _ratio_to_float(values[2])
    if deg is None or mins is None or secs is None:
        return None
    decimal = deg + (mins / 60.0) + (secs / 3600.0)
    ref = str(getattr(ref_tag, "values", ref_tag) or "").strip().upper()
    if ref in ("S", "W"):
        decimal = -abs(decimal)
    elif ref in ("N", "E"):
        decimal = abs(decimal)
    return round(decimal, 6) if math.isfinite(decimal) else None


def extract_exif_metadata(path: str) -> dict[str, Any]:
    """
    Parse EXIF headers from *path* via ``exifread`` without decoding pixels.

    Returns a normalised dict with keys ``exif_datetime``, ``gps_lat``,
    ``gps_lon``, ``camera_make``, ``camera_model``, ``software``, ``artist``,
    and ``exif_json`` (or ``None`` for absent fields).
    """
    empty: dict[str, Any] = {
        "exif_datetime": None,
        "gps_lat":       None,
        "gps_lon":       None,
        "camera_make":   None,
        "camera_model":  None,
        "software":      None,
        "artist":        None,
        "exif_json":     None,
    }
    try:
        import exifread  # type: ignore
    except ImportError:
        return empty

    try:
        with open(path, "rb") as fh:
            tags = exifread.process_file(fh, details=False)
    except Exception as exc:
        _log.debug("EXIF read skipped for %s: %s", path, exc)
        return empty

    if not tags:
        return empty

    def _str_tag(key: str) -> str | None:
        raw = tags.get(key)
        if raw is None:
            return None
        val = str(raw).strip()
        return val or None

    gps_lat = None
    gps_lon = None
    if "GPS GPSLatitude" in tags and "GPS GPSLatitudeRef" in tags:
        lat = _dms_to_decimal(tags["GPS GPSLatitude"], tags["GPS GPSLatitudeRef"])
        if lat is not None and -90.0 <= lat <= 90.0:
            gps_lat = lat
    if "GPS GPSLongitude" in tags and "GPS GPSLongitudeRef" in tags:
        lon = _dms_to_decimal(tags["GPS GPSLongitude"], tags["GPS GPSLongitudeRef"])
        if lon is not None and -180.0 <= lon <= 180.0:
            gps_lon = lon

    make = _str_tag("Image Make")
    model = _str_tag("Image Model")
    if make and model and not model.lower().startswith(make.lower()):
        camera_model = f"{make} {model}"
    else:
        camera_model = model or make

    exif_dt = (
        _str_tag("EXIF DateTimeOriginal")
        or _str_tag("EXIF DateTimeDigitized")
        or _str_tag("Image DateTime")
    )
    software = _str_tag("Image Software")
    artist = _str_tag("Image Artist") or _str_tag("EXIF CameraOwnerName")

    compact: dict[str, str] = {}
    for key in _KEEP_EXIF_KEYS:
        val = _str_tag(key)
        if val:
            compact[key] = val[:240]
    if gps_lat is not None and gps_lon is not None:
        compact["GPS Decimal"] = f"{gps_lat:.6f}, {gps_lon:.6f}"

    return {
        "exif_datetime": exif_dt,
        "gps_lat":       gps_lat,
        "gps_lon":       gps_lon,
        "camera_make":   make,
        "camera_model":  camera_model,
        "software":      software,
        "artist":        artist,
        "exif_json":     json.dumps(compact, ensure_ascii=False) if compact else None,
    }


def emit_exif_evidence(
    exif: dict[str, Any],
    source: str,
    *,
    content_sha256: str = "",
    record_to_case: bool = True,
) -> list[dict[str, Any]]:
    """
    Convert high-signal EXIF findings (GPS coordinates, camera serial/model,
    author/artist, and any embedded emails/URLs) into standard ScannUs evidence
    records and optionally append them to ``state.CURRENT_CASE`` and ``FindingsHub``.
    """
    if not exif:
        return []
    found_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    records: list[dict[str, Any]] = []

    def _add(category: str, value: str, confidence: str = "high") -> None:
        records.append({
            "category":       category,
            "value":          value,
            "confidence":     confidence,
            "source":         source,
            "tool":           "vision:exif",
            "found_at":       found_at,
            "content_sha256": content_sha256,
        })

    if exif.get("gps_lat") is not None and exif.get("gps_lon") is not None:
        _add("gps_coordinates", f"{exif['gps_lat']:.6f}, {exif['gps_lon']:.6f}", "high")
    if exif.get("camera_model"):
        _add("camera_model", str(exif["camera_model"]), "medium")
    if exif.get("artist"):
        _add("exif_author", str(exif["artist"]), "medium")

    if exif.get("exif_json"):
        try:
            from search.smart_search import extract_information
            blob = exif["exif_json"]
            extracted = extract_information(blob) or {}
            for email in extracted.get("emails") or []:
                _add("emails", email, "high")
            for phone in extracted.get("phones") or []:
                _add("phones", phone, "medium")
        except Exception:
            pass

    if record_to_case and records:
        state.add_evidence(records)
        get_hub().ingest_evidence(records)
    return records
