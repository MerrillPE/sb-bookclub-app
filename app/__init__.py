import os
from flask import Flask, redirect, render_template, url_for

from flask_login import current_user, login_required

from app.extensions import db, migrate, login_manager
from app.config import Config

def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    
    if test_config is None:
        app.config.from_object(Config)
    else:
        app.config.from_mapping(test_config)
        
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    
    from app import models # noqa: F401
    
    os.makedirs(app.instance_path, exist_ok=True)
    
    @app.route("/")
    def home():
        if current_user.is_authenticated:
            return redirect(url_for("books.index"))
        return redirect(url_for("auth.login"))

    @app.route("/bylaws")
    @login_required
    def bylaws():
        # Admin-editable (/admin/bylaws); the newest BylawsRevision is the current text, falling
        # back to the built-in draft until an admin saves for the first time.
        from app.bylaws import DEFAULT_BYLAWS_TEXT, parse_bylaws
        from app.models import BylawsRevision
        current = BylawsRevision.latest()
        preamble, articles = parse_bylaws(current.text if current else DEFAULT_BYLAWS_TEXT)
        return render_template("bylaws.html", preamble=preamble, articles=articles, current=current)

    from app import auth
    app.register_blueprint(auth.bp)
    
    from app import books
    app.register_blueprint(books.bp)

    from app import admin
    app.register_blueprint(admin.bp)

    from app import members
    app.register_blueprint(members.bp)

    @app.template_filter("nice_date")
    def nice_date(value):
        # "Sep 3, 2026" -- built by hand rather than strftime("%-d"), which is glibc-only and
        # raises ValueError on Windows.
        return f"{value:%b} {value.day}, {value.year}" if value else ""

    @app.template_filter("meeting_time")
    def meeting_time(value):
        # "Thu, Oct 9 \u00b7 7:00 PM" -- portable (no %-d / %-I, see nice_date above).
        return f"{value:%a}, {value:%b} {value.day} \u00b7 {value.hour % 12 or 12}:{value:%M} {value:%p}"

    @app.template_filter("countdown")
    def countdown(value):
        # Relative day label for a club wall-clock datetime (see club_time.club_now).
        from app.club_time import club_now
        days = (value.date() - club_now().date()).days
        if days == 0:
            return "Today"
        if days == 1:
            return "Tomorrow"
        if days > 1:
            return f"In {days} days"
        return "Yesterday" if days == -1 else f"{-days} days ago"

    @app.template_filter("title_seed")
    def title_seed(value):
        # Stable per-title number used to pick a generated cover/spine's colour and size.
        # Keyed on the title (not the row id) so the add-book form's live preview -- which has
        # no id yet -- can compute the same value client-side (see titleSeed() in books.js).
        return sum(ord(c) for c in (value or ""))

    @app.cli.command("create-invite")
    def create_invite():
        from app.models import Invite
        invite = Invite.create()
        print(f"Invite token: {invite.token}")
        print(f"Registration link: /auth/register/{invite.token}")

    return app