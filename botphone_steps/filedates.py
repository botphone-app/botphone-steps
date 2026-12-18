"""Rename + date files: one shared module.

Used by every path that names a file after a date and writes that date into it, so they cannot drift apart:
- the live tool `name_and_date_files` (POST /phones/{name}/files/name-and-date, MCP), on files a bot pulled itself;
- the step list: `pull {date, name, time, pattern}` and the `name_and_date_files` step;
- every task's ctx.finalize.

Rules (the same everywhere):
    name     file_name(pattern, date, name, nn) + extension (".jpg" for a JPEG), pattern default {date}_{name}_{nn},
             nn two digits (more when needed), counting per date and name after start_nn
    time     "HH:MM"        -> every file at HH:MM:00 + nn seconds          (12:00 -> 12:00:01, 12:00:02, ...)
             "HH:MM/HH:MM"  -> nn 1 at the first time + 1 s, the others at the second time + nn seconds
             (09:00/17:00 -> 09:00:01, 17:00:02, 17:00:03, ...), in the given zone
    EXIF     DateTime, DateTimeOriginal, DateTimeDigitized (CreateDate), OffsetTime, OffsetTimeOriginal,
             OffsetTimeDigitized; the EXIF thumbnail is dropped; the image data is not re-encoded (botphone_steps/exif.py)
Only JPEG gets EXIF; other files keep their bytes (exif_written False).
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Optional

from . import exif as EXIF

PATTERN_DEFAULT = "{date}_{name}_{nn}"
PATTERN_RE = re.compile(r"^(?:[A-Za-z0-9_.-]|\{date\}|\{name\}|\{nn\})+$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d(/([01]\d|2[0-3]):[0-5]\d)?$")
KIND_RE = re.compile(r"^[a-z]{1,20}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
OFFSET_RE = re.compile(r"^([+-])(\d{2}):(\d{2})$")
NAME_DEFAULT = "file"
TIME_DEFAULT = "12:00"
MAX_NN = 9999


def file_name(pattern: Optional[str], day: str, name: str, nn: int) -> str:
    """A dated file's name without extension: {date} {name} {nn} (nn two digits, more if needed)."""
    return (pattern or PATTERN_DEFAULT).replace("{date}", day).replace("{name}", name).replace("{nn}", "%02d" % nn)


def extension(data: bytes, ext: str = "") -> str:
    """The extension a dated file gets: .jpg for a JPEG, else its own (ext like '.png'; '' or '(none)' for none)."""
    if EXIF.is_jpeg(data):
        return ".jpg"
    return "" if ext in ("", "(none)") else ext


def taken_at(day: str, time: str, nn: int, tz: dt.tzinfo) -> dt.datetime:
    """The capture time of the nn-th file of a date (rules above)."""
    t1, _, t2 = (time or TIME_DEFAULT).partition("/")
    hh, mm = (int(x) for x in (t2 if t2 and nn > 1 else t1).split(":"))
    y, mo, dd = (int(x) for x in day.split("-"))
    return dt.datetime(y, mo, dd, hh, mm, 0, tzinfo=tz) + dt.timedelta(seconds=nn)


def parse_tz(s: Optional[str]) -> dt.tzinfo:
    """'+08:00' / '-05:30' (a fixed offset) or an IANA name ('Asia/Singapore'); None -> UTC. ValueError if bad."""
    if not s:
        return dt.timezone.utc
    m = OFFSET_RE.match(s)
    if m:
        h, mi = int(m.group(2)), int(m.group(3))
        if h > 14 or mi > 59:
            raise ValueError("offset out of range")
        off = dt.timedelta(hours=h, minutes=mi) * (1 if m.group(1) == "+" else -1)
        return dt.timezone(off)
    from zoneinfo import ZoneInfo
    try:
        return ZoneInfo(s)
    except Exception as e:  # noqa: BLE001
        raise ValueError("unknown time zone %r" % s[:40]) from e


def problems(day=None, name=None, pattern=None, time=None, tz=None, start_nn=None) -> list:
    """Every problem with these settings (empty = fine). Plain words, for a 422 or a step-list finding."""
    out = []
    if day is not None:
        ok = isinstance(day, str) and DATE_RE.match(day)
        if ok:
            try:
                dt.date.fromisoformat(day)
            except ValueError:
                ok = False
        if not ok:
            out.append("date is YYYY-MM-DD, e.g. 2026-11-26")
    if name is not None and (not isinstance(name, str) or not KIND_RE.match(name)):
        out.append("name is a lower-case word (default %s); it goes into {name}" % NAME_DEFAULT)
    if pattern is not None and (not isinstance(pattern, str) or len(pattern) > 60 or not PATTERN_RE.match(pattern)
                                or "{nn}" not in pattern or "{date}" not in pattern):
        out.append("pattern is the file name without extension, made of letters, digits, _ . - and {date} {name} {nn}; "
                   "it needs {date} and {nn} (default %s)" % PATTERN_DEFAULT)
    if time is not None and (not isinstance(time, str) or not TIME_RE.match(time)):
        out.append("time is HH:MM (the files get HH:MM:01, :02, ...) or HH:MM/HH:MM (the first file at the first time, "
                   "the others at the second)")
    if tz is not None:
        try:
            parse_tz(tz)
        except ValueError:
            out.append("time_zone is an offset like +08:00 or a zone name like Asia/Singapore")
    if start_nn is not None and (not isinstance(start_nn, int) or isinstance(start_nn, bool) or not 0 <= start_nn <= MAX_NN):
        out.append("start_nn is 0-%d: the highest NN already used for this date and name (the next file gets it + 1)" % MAX_NN)
    return out


def plan(day: str, name: str, datas: list, pattern: Optional[str] = None, time: Optional[str] = None,
         tz: dt.tzinfo = dt.timezone.utc, start_nn: int = 0, exts: Optional[list] = None) -> list:
    """[(filename, taken_at, nn)] for files of one date and name, in the given order."""
    out = []
    for j, data in enumerate(datas):
        nn = start_nn + j + 1
        ext = extension(data, (exts or [""] * len(datas))[j])
        out.append((file_name(pattern, day, name, nn) + ext, taken_at(day, time, nn, tz), nn))
    return out


def apply(data: bytes, ts: dt.datetime) -> tuple:
    """(bytes with the capture dates written, exif_written). A JPEG gets EXIF; anything else is returned as is."""
    if EXIF.is_jpeg(data):
        return EXIF.set_capture_time(data, ts), True
    return data, False


def check(raw: bytes, out: bytes, filename: str, ts: dt.datetime, exif_written: bool, pattern: Optional[str] = None,
          day: Optional[str] = None, name: Optional[str] = None, nn: Optional[int] = None) -> list:
    """The dry-run check of one dated file -> problems (empty = fine): the name is the pattern's, the EXIF reads back
    as ts with its offset, and nothing but the EXIF segment changed (the image data after it is the same bytes)."""
    probs = []
    if day is not None and name is not None and nn is not None:
        want = file_name(pattern, day, name, nn)
        rest = filename[len(want):] if filename.startswith(want) else None
        if rest is None or (rest and not re.fullmatch(r"\.[A-Za-z0-9]{1,8}", rest)):
            probs.append("name %s is not %s" % (filename, want))
    if not exif_written:
        return probs
    try:
        got = EXIF.read_capture_time(out)
    except Exception as e:  # noqa: BLE001
        return probs + ["EXIF does not read back: %s" % str(e)[:80]]
    t, off = EXIF.exif_time(ts), EXIF.offset_of(ts)
    for k in ("DateTime", "DateTimeOriginal", "DateTimeDigitized"):
        if got.get(k) != t:
            probs.append("EXIF %s is %r, not %r" % (k, got.get(k), t))
    for k in ("OffsetTime", "OffsetTimeOriginal"):
        if got.get(k) != off:
            probs.append("EXIF %s is %r, not %r" % (k, got.get(k), off))
    if image_data(out) != image_data(raw):
        probs.append("the image data changed (only the EXIF may change)")
    return probs


def image_data(data: bytes) -> bytes:
    """The JPEG without its metadata segments (APP0-APP15: JFIF, EXIF, XMP, ICC...; COM comments): what decodes to the
    pixels (tables, frame header, scans) and must stay byte-for-byte the same when dates are written. Fill bytes
    (0xFF 0xFF) between segments are skipped; a pixel-identical file never reads as changed (a JFIF
    header dropped by the EXIF writer was reported as changed image data)."""
    if not EXIF.is_jpeg(data):
        return data
    i, out = 2, [data[:2]]
    while i + 4 <= len(data) and data[i] == 0xFF:
        marker = data[i + 1]
        if marker == 0xFF:  # fill byte
            i += 1
            continue
        if marker == 0xDA:  # start of scan: the rest is image data
            break
        seg_len = int.from_bytes(data[i + 2:i + 4], "big")
        if not (0xE0 <= marker <= 0xEF or marker == 0xFE):
            out.append(data[i:i + 2 + seg_len])
        i += 2 + seg_len
    out.append(data[i:])
    return b"".join(out)
