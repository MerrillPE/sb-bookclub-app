from datetime import datetime
from zoneinfo import ZoneInfo

from flask import current_app


def club_now():
    """Current wall-clock time in the club's timezone (CLUB_TIMEZONE), timezone-naive -- the
    same convention Meeting.starts_at is stored in, so the two compare directly."""
    return datetime.now(ZoneInfo(current_app.config["CLUB_TIMEZONE"])).replace(tzinfo=None)
