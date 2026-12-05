from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent.parent


def _normalize_db_uri(uri):
    # Some Postgres hosts still hand out "postgres://" URLs, but SQLAlchemy 1.4+ requires
    # the "postgresql://" scheme.
    if uri and uri.startswith("postgres://"):
        return uri.replace("postgres://", "postgresql://", 1)
    return uri


class Config:
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SECRET_KEY = os.environ.get("SECRET_KEY")
    SQLALCHEMY_DATABASE_URI = _normalize_db_uri(
        os.environ.get("SQLALCHEMY_DATABASE_URI") or os.environ.get("DATABASE_URL")
    ) or f"sqlite:///{BASE_DIR / 'instance' / 'app.db'}"
    # Neon (like most managed/serverless Postgres) closes idle connections server-side, and a
    # low-traffic app like this one leaves pooled connections idle often enough to hit it --
    # without this, SQLAlchemy can hand out an already-dead connection and the query fails with
    # "SSL connection has been closed unexpectedly". pre_ping tests each connection before use
    # and transparently reconnects instead. Harmless no-op on SQLite (local dev).
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    # IANA timezone the club meets in. Meeting times are stored as naive wall-clock times in
    # this zone (see Meeting in models.py); it's only used to work out "now" for upcoming/past
    # meetings, since the production server itself runs in UTC.
    CLUB_TIMEZONE = os.environ.get("CLUB_TIMEZONE", "America/Los_Angeles")