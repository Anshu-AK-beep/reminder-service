"""Pure scheduling math. No DB, no clock reads -> trivially testable."""
import calendar
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


def clamp_due(year: int, month: int, due_day: int) -> date:
    """Due day 31 in February means Feb 28/29, not an error and not 'skip the month'."""
    return date(year, month, min(due_day, calendar.monthrange(year, month)[1]))


def parse_hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def next_occurrence(due_day: int, days_before: int, notify_time: str, tz: str,
                    after: datetime) -> tuple[date, datetime]:
    """First (due_date, fire_at_utc) whose fire time is strictly after `after`."""
    zone = ZoneInfo(tz)
    local = after.astimezone(zone)
    for i in range(0, 4):  # current month .. +3 covers days_before<=7 with room to spare
        mm = local.month + i
        yy = local.year + (mm - 1) // 12
        mm = (mm - 1) % 12 + 1
        due = clamp_due(yy, mm, due_day)
        fire_local = datetime.combine(due - timedelta(days=days_before),
                                      parse_hhmm(notify_time), tzinfo=zone)
        fire_utc = fire_local.astimezone(timezone.utc)
        if fire_utc > after:
            return due, fire_utc
    raise RuntimeError("unreachable: no occurrence within 4 months")
