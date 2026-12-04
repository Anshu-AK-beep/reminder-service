from datetime import date, datetime, timezone
from app.schedule import clamp_due, next_occurrence

UTC = timezone.utc


def test_clamp_month_end():
    assert clamp_due(2026, 2, 31) == date(2026, 2, 28)
    assert clamp_due(2028, 2, 31) == date(2028, 2, 29)   # leap year
    assert clamp_due(2026, 4, 31) == date(2026, 4, 30)
    assert clamp_due(2026, 1, 31) == date(2026, 1, 31)


def test_fire_time_is_local_converted_to_utc():
    # due 5th, 1 day before, 09:00 IST => 4th 09:00 IST => 03:30 UTC
    due, fire = next_occurrence(5, 1, "09:00", "Asia/Kolkata", datetime(2026, 12, 1, tzinfo=UTC))
    assert due == date(2026, 12, 5)
    assert fire == datetime(2026, 12, 4, 3, 30, tzinfo=UTC)


def test_rolls_to_next_month_when_passed():
    due, fire = next_occurrence(5, 1, "09:00", "Asia/Kolkata", datetime(2026, 12, 10, tzinfo=UTC))
    assert due == date(2027, 1, 5)


def test_year_rollover_and_feb_clamp():
    due, _ = next_occurrence(31, 0, "09:00", "Asia/Kolkata", datetime(2027, 1, 31, 12, tzinfo=UTC))
    assert due == date(2027, 2, 28)


def test_reminder_window_crossing_month_boundary():
    # due on the 2nd, 7 days before => fires in the PREVIOUS month
    due, fire = next_occurrence(2, 7, "09:00", "Asia/Kolkata", datetime(2026, 12, 20, tzinfo=UTC))
    assert due == date(2027, 1, 2) and fire.month == 12 and fire.day == 26


def test_strictly_after():
    _, fire = next_occurrence(5, 1, "09:00", "Asia/Kolkata", datetime(2026, 12, 1, tzinfo=UTC))
    _, nxt = next_occurrence(5, 1, "09:00", "Asia/Kolkata", fire)
    assert nxt > fire


def test_dst_zone_works():
    due, fire = next_occurrence(15, 0, "09:00", "America/New_York", datetime(2026, 3, 1, tzinfo=UTC))
    assert fire == datetime(2026, 3, 15, 13, 0, tzinfo=UTC)  # EDT (UTC-4) after Mar 8 2026
