from datetime import date

from flask import Blueprint, flash, redirect, render_template, url_for

from flask_login import current_user, login_required
from sqlalchemy import func

from app.extensions import db
from app.members.forms import ProfileForm
from app.models import Book, Member, Quote
from app.rotation import pick_rotation


bp = Blueprint("members", __name__, url_prefix="/members")

# Admin accounts are separate club-management logins (seeded before any members join,
# used for invites/password resets and site-wide edits), not reading members -- so they're
# left out of the members section entirely, same as the "Picked by" choices in books/routes.py.


def _by_reading_date(book):
    return book.reading_start_date or date.min


def _others_average(rating):
    """The book's average score from everyone *except* this rating's author, or None if
    nobody else has rated it -- used to compare a member's taste against the rest of the club."""
    others = [r.score for r in rating.book.ratings if r.member_id != rating.member_id]
    return sum(others) / len(others) if others else None


@bp.route("/")
@login_required
def index():
    members = Member.query.filter_by(is_admin=False).order_by(Member.display_name).all()
    books = Book.query.all()
    cards = []
    for member in members:
        picks = sorted((b for b in books if b.picked_by_id == member.id), key=_by_reading_date, reverse=True)
        scores = [r.score for r in member.ratings]
        cards.append({
            "member": member,
            "picks": picks,
            "review_count": len(scores),
            "avg_given": sum(scores) / len(scores) if scores else None,
        })
    return render_template("members/index.html", cards=cards, rotation=pick_rotation())


@bp.route("/<int:member_id>")
@login_required
def profile(member_id):
    member = Member.query.filter_by(id=member_id, is_admin=False).first_or_404()
    picks = sorted(Book.query.filter_by(picked_by_id=member.id).all(), key=_by_reading_date, reverse=True)
    reviews = sorted(member.ratings, key=lambda r: (_by_reading_date(r.book), r.created_at), reverse=True)
    quotes = Quote.query.filter_by(member_id=member.id).order_by(Quote.created_at.desc()).all()

    scores = [r.score for r in reviews]
    rated_picks = [b.average_rating for b in picks if b.average_rating is not None]
    # Positive = scores more generously than the rest of the club, on the same books.
    deltas = [r.score - avg for r in reviews if (avg := _others_average(r)) is not None]

    return render_template(
        "members/profile.html",
        member=member,
        picks=picks,
        quotes=quotes,
        reviews=[(r, _others_average(r)) for r in reviews],
        avg_given=sum(scores) / len(scores) if scores else None,
        picks_avg=sum(rated_picks) / len(rated_picks) if rated_picks else None,
        taste_delta=sum(deltas) / len(deltas) if deltas else None,
    )


@bp.route("/me/edit", methods=["GET", "POST"])
@login_required
def edit_profile():
    """Lets anyone -- admins included -- change their own display name (it defaults to the
    username at registration). Usernames stay fixed; they're the login identifier."""
    form = ProfileForm(obj=current_user)
    if form.validate_on_submit():
        name = form.display_name.data.strip()
        # display_name has a DB unique constraint; check case-insensitively up front so two
        # members can't end up as "Maya" and "maya", and so the user gets a form error rather
        # than an IntegrityError.
        taken = Member.query.filter(func.lower(Member.display_name) == name.lower(), Member.id != current_user.id).first()
        if not name:
            form.display_name.errors.append("Display name can't be blank.")
        elif taken:
            form.display_name.errors.append("Another member already uses that name.")
        else:
            current_user.display_name = name
            db.session.commit()
            flash("Profile updated.", "success")
            if current_user.is_admin:
                return redirect(url_for("books.index"))
            return redirect(url_for("members.profile", member_id=current_user.id))
    return render_template("members/edit.html", form=form)
