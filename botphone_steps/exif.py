"""Write capture dates into photos: the time fix lives in Bot Phone's extract step.

Some apps' downloads are JPEGs with no EXIF at all, so Google Photos and other viewers
sort them by download time. We write the post's date the same way an exiftool step would
(`-AllDates=<date> HH:MM:SS`, file mtime the same) and add the zone tags exiftool's AllDates does not set:

    IFD0  DateTime (ModifyDate)        "YYYY:MM:DD HH:MM:SS"
    Exif  DateTimeOriginal             same
    Exif  DateTimeDigitized (CreateDate) same
    Exif  OffsetTime / OffsetTimeOriginal / OffsetTimeDigitized   "+08:00"

Library: piexif (pure Python, MIT, pinned in platform/deploy/requirements.txt); no exiftool in the CP image.
Only JPEG is written. Anything else is left untouched and the caller records exif_written=false in the manifest
(PNG/HEIC/video would need their own metadata format).
"""
from __future__ import annotations

import datetime as dt
import io
import os

JPEG_MAGIC = b"\xff\xd8\xff"


def is_jpeg(data: bytes) -> bool:
    return data[:3] == JPEG_MAGIC


def exif_time(ts: dt.datetime) -> str:
    return ts.strftime("%Y:%m:%d %H:%M:%S")


def offset_of(ts: dt.datetime) -> str:
    off = ts.utcoffset()
    if off is None:
        raise ValueError("timestamp needs a zone")
    mins = int(off.total_seconds() // 60)
    sign = "+" if mins >= 0 else "-"
    return "%s%02d:%02d" % (sign, abs(mins) // 60, abs(mins) % 60)


def set_capture_time(data: bytes, ts: dt.datetime) -> bytes:
    """Return the JPEG bytes with capture dates set to ts (an aware datetime). Keeps any other EXIF already there.
    Raises ValueError for non-JPEG input."""
    import piexif

    if not is_jpeg(data):
        raise ValueError("not a JPEG")
    try:
        ex = piexif.load(data)
    except Exception:  # noqa: BLE001 - broken or missing EXIF: start clean
        ex = {"0th": {}, "Exif": {}, "GPS": {}, "1st": {}, "thumbnail": None}
    t, off = exif_time(ts).encode(), offset_of(ts).encode()
    ex.setdefault("0th", {})[piexif.ImageIFD.DateTime] = t
    e = ex.setdefault("Exif", {})
    e[piexif.ExifIFD.DateTimeOriginal] = t
    e[piexif.ExifIFD.DateTimeDigitized] = t
    e[piexif.ExifIFD.OffsetTime] = off
    e[piexif.ExifIFD.OffsetTimeOriginal] = off
    e[piexif.ExifIFD.OffsetTimeDigitized] = off
    ex["thumbnail"] = None
    ex.pop("1st", None)
    buf = io.BytesIO()
    piexif.insert(piexif.dump(ex), data, buf)
    out = buf.getvalue()
    # piexif drops a JFIF APP0 segment right after SOI (it puts the EXIF in its place): keep it, so only the EXIF changes
    if data[2:4] == b"\xff\xe0" and out[2:4] != b"\xff\xe0":
        app0 = data[2:4 + int.from_bytes(data[4:6], "big")]
        out = out[:2] + app0 + out[2:]
    return out


def read_capture_time(data: bytes) -> dict:
    """{'DateTimeOriginal': ..., 'OffsetTimeOriginal': ...} as strings (for tests and checks)."""
    import piexif

    ex = piexif.load(data)
    g = lambda d, k: (ex.get(d, {}).get(k) or b"").decode()  # noqa: E731
    return {"DateTime": g("0th", piexif.ImageIFD.DateTime),
            "DateTimeOriginal": g("Exif", piexif.ExifIFD.DateTimeOriginal),
            "DateTimeDigitized": g("Exif", piexif.ExifIFD.DateTimeDigitized),
            "OffsetTimeOriginal": g("Exif", piexif.ExifIFD.OffsetTimeOriginal),
            "OffsetTime": g("Exif", piexif.ExifIFD.OffsetTime)}


def set_mtime(path: str, ts: dt.datetime) -> None:
    t = ts.timestamp()
    os.utime(path, (t, t))
