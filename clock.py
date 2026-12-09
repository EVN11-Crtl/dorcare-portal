from datetime import datetime, timedelta, timezone

PHT = timezone(timedelta(hours=8), "PHT")


def now():
    return datetime.now(PHT).replace(tzinfo=None)


def today():
    return now().date()
