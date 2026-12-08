"""The portal keeps Philippine time, wherever the server is. Cloud servers usually run on UTC.

Fixed at UTC+8 (the Philippines has no daylight saving), so it needs no time zone files on Windows."""
from datetime import datetime, timedelta, timezone

PHT = timezone(timedelta(hours=8), "PHT")


def now():
    return datetime.now(PHT).replace(tzinfo=None)  # stored as plain local text, like before


def today():
    return now().date()
