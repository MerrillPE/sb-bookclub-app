from datetime import datetime
from zoneinfo import ZoneInfo

from flask import current_app

# Matches Config.CLUB_TIMEZONE's default; used when an app is built from a bare test_config.
DEFAULT_CLUB_TIMEZONE = "America/Los_Angeles"


def club_now():
    """Current wall-clock time in the club's timezone (CLUB_TIMEZONE), timezone-naive -- the
    same convention Meeting.starts_at is stored in, so the two compare directly."""
    return datetime.now(ZoneInfo(current_app.config.get("CLUB_TIMEZONE", DEFAULT_CLUB_TIMEZONE))).replace(tzinfo=None)
