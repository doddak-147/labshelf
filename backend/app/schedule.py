from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
HOUR = timedelta(hours=1)
HORIZON = timedelta(days=30)
PICKUP_GRACE = timedelta(minutes=20)


def today():
    return datetime.now(KST).date()


def opening(day: date):
    return datetime.combine(day, time(9), KST)


def booking_window():
    now = datetime.now(KST)
    day = now.date()
    suggested = day if now <= opening(day) + 8 * HOUR else day + timedelta(days=1)
    return {"today": day, "suggested": suggested, "last_date": day + HORIZON}


def starts_for(day: date):
    now = datetime.now(KST)
    first = opening(day)
    return [first + n * HOUR for n in range(9) if first + n * HOUR >= now]


def calendar_starts(day: date):
    return [opening(day) + n * HOUR for n in range(9)]


def valid_window(start: datetime, end: datetime):
    now = datetime.now(KST)
    start = start.astimezone(KST)
    end = end.astimezone(KST)
    day = start.date()
    first = opening(day)
    return (
        start >= now
        and day <= now.date() + HORIZON
        and first <= start < end <= first + 9 * HOUR
        and end - start <= 4 * HOUR
        and start.minute == start.second == start.microsecond == 0
        and end.minute == end.second == end.microsecond == 0
    )
