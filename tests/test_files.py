"""Naming and dating collected files (botphone_steps.filedates)."""
import datetime as dt

from botphone_steps import filedates


def test_file_names_follow_the_pattern():
    assert filedates.file_name(None, "2026-11-18", "photo", 5) == "2026-11-18_photo_05"
    assert filedates.file_name("{name}-{nn}", "2026-11-18", "trip", 12) == "trip-12"


def test_times_are_the_given_time_plus_the_file_number():
    ts = filedates.taken_at("2026-11-18", "12:00", 3, dt.timezone.utc)
    assert (ts.hour, ts.minute, ts.second) == (12, 0, 3)


def test_bad_inputs_are_listed():
    assert filedates.problems(day="18 Nov", name="photo")
