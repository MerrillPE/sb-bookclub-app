import os
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from itertools import combinations
from statistics import pstdev

import requests
from flask import (
    Blueprint, Response, abort, current_app, flash, jsonify, redirect, render_template,
    request, url_for
)

from flask_login import login_required, current_user

from app.models import Book, Rating, Member, BookStatus, Meeting, Quote
from app.extensions import db
from app.books.forms import BookForm, RatingForm, DeleteForm, MeetingForm, QuoteForm
from app.rotation import pick_rotation


bp = Blueprint("books", __name__, url_prefix="/books")

_OPEN_LIBRARY_HEADERS = {
    "User-Agent": "sb-bookclub-app/1.0 ({})".format(
        os.environ.get("OPEN_LIBRARY_CONTACT", "no-contact-configured")
    )
}


def _picked_by_choices():
    return [("", "- None -")] + [
        (m.id, m.display_name) for m in Member.query.filter_by(is_admin=False).all()
    ]


def _can_manage(book):
    return current_user.id == book.picked_by_id or current_user.is_admin


_LIST_STATUS_ORDER = [BookStatus.CURRENTLY_READING, BookStatus.TO_BE_READ, BookStatus.FINISHED, BookStatus.ABANDONED]


def _sort_books(all_books, sort):
    if sort == "status":
        order = {s: i for i, s in enumerate(BookStatus)}
        return sorted(all_books, key=lambda b: order[b.status])
    if sort == "rating":
        return sorted(all_books, key=lambda b: b.average_rating or 0, reverse=True)
    if sort == "reading_first":
        order = {s: i for i, s in enumerate(_LIST_STATUS_ORDER)}
        by_date = sorted(all_books, key=lambda b: b.reading_start_date or date.min, reverse=True)
        return sorted(by_date, key=lambda b: order[b.status])  # stable sort preserves date order within each status group
    # "start_date" (default): most recently started first. created_at ("date added") is
    # deliberately not offered as a frontend sort — it's record-keeping metadata (when the
    # row was created), not something a reader cares about; reading_start_date is.
    return sorted(all_books, key=lambda b: b.reading_start_date or date.min, reverse=True)


def _group_by_year(books):
    # books must already be date-sorted; returns [(year or None, [books...]), ...] in order.
    groups = []
    for book in books:
        year = book.reading_start_date.year if book.reading_start_date else None
        if groups and groups[-1][0] == year:
            groups[-1][1].append(book)
        else:
            groups.append((year, [book]))
    return groups


def _club_stats(books):
    finished = [b for b in books if b.is_finished]
    rated = [b for b in finished if b.average_rating is not None]
    start_years = [b.reading_start_date.year for b in books if b.reading_start_date]
    return {
        "finished": len(finished),
        "since": min(start_years) if start_years else None,
        "avg_rating": sum(b.average_rating for b in rated) / len(rated) if rated else None,
        "top_rated": max(rated, key=lambda b: b.average_rating) if rated else None,
    }


@bp.route("/")
@login_required
def index():
    status_filter = request.args.get("status", "")
    sort = request.args.get("sort", "reading_first")

    query = Book.query
    if status_filter in BookStatus.__members__:
        query = query.filter_by(status=BookStatus[status_filter])

    all_books = _sort_books(query.all(), sort)

    # The default, unfiltered view is laid out as a bookshelf rather than one flat grid:
    # Currently Reading books get a featured banner, then "Up Next" (To Be Read) face-out,
    # then past reads as spines on one shelf per start year. Any explicit filter/sort -- or
    # ?view=grid, the "Covers" toggle -- falls back to the plain cover grid so the user's
    # chosen ordering is shown as-is.
    sections = None
    stats = None
    view = request.args.get("view", "shelf")
    if sort == "reading_first" and not status_filter and view != "grid":
        stats = _club_stats(all_books)
        rotation = pick_rotation()
        stats["next_to_pick"] = rotation[0][0] if rotation else None
        sections = {
            "current": [b for b in all_books if b.status == BookStatus.CURRENTLY_READING],
            "up_next": [b for b in all_books if b.status == BookStatus.TO_BE_READ],
            "history": _group_by_year(
                _sort_books([b for b in all_books if b.status in (BookStatus.FINISHED, BookStatus.ABANDONED)], "start_date")
            ),
        }

    return render_template(
        "books/list.html",
        books=all_books,
        sections=sections,
        stats=stats,
        today=date.today(),
        status_choices=[(s.name, s.value.replace("_", " ").title()) for s in BookStatus],
        selected_status=status_filter,
        selected_sort=sort,
        view=view,
    )


def _is_valid_isbn(digits):
    if len(digits) == 10:
        if not re.fullmatch(r"\d{9}[\dXx]", digits):
            return False
        total = sum((10 - i) * (10 if c in "Xx" else int(c)) for i, c in enumerate(digits))
        return total % 11 == 0
    if len(digits) == 13:
        if not digits.isdigit():
            return False
        total = sum((1 if i % 2 == 0 else 3) * int(c) for i, c in enumerate(digits))
        return total % 10 == 0
    return False


def _open_library_candidate(doc, fallback_isbn=""):
    cover_i = doc.get("cover_i")
    return {
        "title": doc.get("title", ""),
        "author": (doc.get("author_name") or [""])[0],
        "year": doc.get("first_publish_year"),
        "cover_url": f"https://covers.openlibrary.org/b/id/{cover_i}-L.jpg" if cover_i else "",
        "isbn": fallback_isbn or (doc.get("isbn") or [""])[0],
        "work_key": doc.get("key"),
    }


@bp.route("/api/lookup")
@login_required
def lookup_book():
    isbn = request.args.get("isbn", "").strip()
    title = request.args.get("title", "").strip()
    author = request.args.get("author", "").strip()

    if not isbn and not title and not author:
        return jsonify({"error": "No match found"})

    normalized_isbn = re.sub(r"[\s-]", "", isbn) if isbn else ""
    if normalized_isbn and not _is_valid_isbn(normalized_isbn):
        return jsonify({"error": "No match found"})

    params = {"limit": 5, "fields": "title,author_name,cover_i,first_publish_year,isbn,key"}
    if normalized_isbn:
        params["isbn"] = normalized_isbn
    else:
        if title:
            params["title"] = title
        if author:
            params["author"] = author

    try:
        resp = requests.get(
            "https://openlibrary.org/search.json",
            params=params,
            headers=_OPEN_LIBRARY_HEADERS,
            timeout=5,
        )
        resp.raise_for_status()
        docs = resp.json().get("docs", [])
    except (requests.RequestException, ValueError) as exc:
        current_app.logger.warning("Open Library lookup failed: %s", exc)
        return jsonify({"error": "No match found"})

    if normalized_isbn:
        # search.json's isbn param is a loose search term, not an exact filter, so it can
        # return an unrelated "closest match" for a garbage ISBN -- only trust a doc that
        # actually lists the requested ISBN among its editions.
        exact = next((doc for doc in docs if normalized_isbn in doc.get("isbn", [])), None)
        if not exact:
            return jsonify({"error": "No match found"})
        return jsonify({"match": _open_library_candidate(exact, fallback_isbn=isbn)})

    if not docs:
        return jsonify({"error": "No match found"})
    return jsonify({"candidates": [_open_library_candidate(doc) for doc in docs[:5]]})


@bp.route("/api/lookup/covers")
@login_required
def lookup_covers():
    work_key = request.args.get("work", "").strip()
    if not re.fullmatch(r"/works/OL\d+W", work_key):
        return jsonify({"covers": []})

    try:
        resp = requests.get(
            f"https://openlibrary.org{work_key}/editions.json",
            params={"limit": 200},
            headers=_OPEN_LIBRARY_HEADERS,
            timeout=5,
        )
        resp.raise_for_status()
        entries = resp.json().get("entries", [])
    except (requests.RequestException, ValueError) as exc:
        current_app.logger.warning("Open Library editions lookup failed: %s", exc)
        return jsonify({"covers": []})

    covers = []
    for entry in entries:
        languages = entry.get("languages") or []
        if any(lang.get("key") != "/languages/eng" for lang in languages):
            continue  # explicitly non-English edition
        cover_ids = [c for c in (entry.get("covers") or []) if c and c > 0]
        if not cover_ids:
            continue  # no real cover art
        isbns = entry.get("isbn_13") or entry.get("isbn_10") or []
        covers.append({
            "cover_url": f"https://covers.openlibrary.org/b/id/{cover_ids[0]}-L.jpg",
            "isbn": isbns[0] if isbns else "",
        })
        if len(covers) >= 12:
            break
    return jsonify({"covers": covers})


@bp.route("/add", methods=["GET", "POST"])
@login_required
def add_book():
    form = BookForm()
    form.picked_by.choices = _picked_by_choices()

    if form.validate_on_submit():
        picked_by_id = form.picked_by.data if current_user.is_admin else current_user.id
        book = Book(
            name=form.title.data,
            author=form.author.data,
            cover_url=form.cover_url.data,
            isbn=form.isbn.data,
            status=BookStatus[form.status.data],
            picked_by_id=picked_by_id,
            added_by_id=current_user.id,
            reading_start_date=form.reading_start_date.data,
            reading_end_date=form.reading_end_date.data,
        )
        db.session.add(book)
        db.session.commit()
        flash(f"Added \"{book.name}\".", "success")
        return redirect(url_for("books.book_detail", book_id=book.id))

    return render_template("books/form.html", form=form)


@bp.route("/<int:book_id>", methods=["GET", "POST"])
@login_required
def book_detail(book_id):
    book = Book.query.get_or_404(book_id)
    ordered_books = _sort_books(Book.query.all(), "start_date")
    idx = next(i for i, b in enumerate(ordered_books) if b.id == book_id)
    newer_book = ordered_books[idx - 1] if idx > 0 else None
    older_book = ordered_books[idx + 1] if idx < len(ordered_books) - 1 else None
    existing_rating = Rating.query.filter_by(book_id=book_id, member_id=current_user.id).first()
    form = RatingForm(obj=existing_rating)
    delete_form = DeleteForm()

    if request.method == "POST" and book.status != BookStatus.FINISHED:
        flash("Ratings can only be submitted for finished books.", "error")
        return redirect(url_for("books.book_detail", book_id=book_id))

    if form.validate_on_submit():
        if existing_rating:
            existing_rating.score = form.score.data
            existing_rating.comment = form.comment.data
        else:
            new_rating = Rating(
                book_id=book_id,
                member_id=current_user.id,
                score=form.score.data,
                comment=form.comment.data,
            )
            db.session.add(new_rating)
        db.session.commit()
        flash("Your rating was saved.", "success")
        return redirect(url_for("books.book_detail", book_id=book_id))

    # Score breakdown for the "club score" panel: whole-star buckets 5..1 (a 4.5 counts as 4).
    buckets = Counter(int(r.score) for r in book.ratings)
    distribution = [(stars, buckets.get(stars, 0)) for stars in range(5, 0, -1)]
    rated_ids = {r.member_id for r in book.ratings}
    # Admin accounts aren't reading members, so they're never "still to weigh in" -- and an
    # admin's own rating (if any) isn't counted toward "N of M members have rated" either.
    unrated_members = [m for m in Member.query.filter_by(is_admin=False).order_by(Member.display_name).all() if m.id not in rated_ids]
    rated_member_count = sum(1 for r in book.ratings if not r.member.is_admin)

    return render_template(
        "books/detail.html",
        book=book,
        can_manage=_can_manage(book),
        meeting_form=MeetingForm(),
        quote_form=QuoteForm(),
        distribution=distribution,
        unrated_members=unrated_members,
        rated_member_count=rated_member_count,
        form=form,
        delete_form=delete_form,
        existing_rating=existing_rating,
        newer_book=newer_book,
        older_book=older_book,
    )


@bp.route("/<int:book_id>/edit", methods=["GET", "POST"])
@login_required
def edit_book(book_id):
    book = Book.query.get_or_404(book_id)
    if not _can_manage(book):
        abort(403)

    form = BookForm(obj=book)
    form.picked_by.choices = _picked_by_choices()

    if request.method == "GET":
        form.title.data = book.name
        form.status.data = book.status.name
        form.picked_by.data = book.picked_by_id

    if form.validate_on_submit():
        book.name = form.title.data
        book.author = form.author.data
        book.cover_url = form.cover_url.data
        book.isbn = form.isbn.data
        book.status = BookStatus[form.status.data]
        book.picked_by_id = form.picked_by.data if current_user.is_admin else current_user.id
        book.reading_start_date = form.reading_start_date.data
        book.reading_end_date = form.reading_end_date.data
        db.session.commit()
        flash("Book updated.", "success")
        return redirect(url_for("books.book_detail", book_id=book.id))

    return render_template("books/form.html", form=form, book=book)


@bp.route("/<int:book_id>/delete", methods=["POST"])
@login_required
def delete_book(book_id):
    if not DeleteForm().validate_on_submit():
        abort(400)
    book = Book.query.get_or_404(book_id)
    if not _can_manage(book):
        abort(403)
    if book.ratings or book.quotes:
        flash("Can't delete a book that has ratings or saved quotes", "error")
        return redirect(url_for("books.book_detail", book_id=book.id))
    name = book.name  # read before commit -- the deleted instance is expired afterwards
    db.session.delete(book)
    db.session.commit()
    flash(f"Deleted \"{name}\".", "success")
    return redirect(url_for("books.index"))


@bp.route("/<int:book_id>/rating/delete", methods=["POST"])
@login_required
def delete_rating(book_id):
    if not DeleteForm().validate_on_submit():
        abort(400)
    rating = Rating.query.filter_by(book_id=book_id, member_id=current_user.id).first_or_404()
    db.session.delete(rating)
    db.session.commit()
    flash("Your rating was deleted.", "success")
    return redirect(url_for("books.book_detail", book_id=book_id))


def _flash_form_errors(form):
    for errors in form.errors.values():
        for error in errors:
            flash(error, "error")


# ---------- Meetings ----------

@bp.route("/<int:book_id>/meetings", methods=["POST"])
@login_required
def add_meeting(book_id):
    book = Book.query.get_or_404(book_id)
    if not _can_manage(book):
        abort(403)
    form = MeetingForm()
    if form.validate_on_submit():
        db.session.add(Meeting(
            book_id=book.id,
            starts_at=form.starts_at.data,
            location=form.location.data or None,
            notes=form.notes.data or None,
            created_by_id=current_user.id,
        ))
        db.session.commit()
        flash("Meeting added.", "success")
    else:
        _flash_form_errors(form)
    return redirect(url_for("books.book_detail", book_id=book.id, _anchor="meetings"))


@bp.route("/meetings/<int:meeting_id>/delete", methods=["POST"])
@login_required
def delete_meeting(meeting_id):
    if not DeleteForm().validate_on_submit():
        abort(400)
    meeting = Meeting.query.get_or_404(meeting_id)
    book_id = meeting.book_id
    if not _can_manage(meeting.book):
        abort(403)
    db.session.delete(meeting)
    db.session.commit()
    flash("Meeting removed.", "success")
    return redirect(url_for("books.book_detail", book_id=book_id, _anchor="meetings"))


def _ics_text(value):
    # RFC 5545 TEXT escaping.
    return (value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n"))


def _ics_fold(line):
    # RFC 5545 wants content lines of at most 75 octets, continued with CRLF + a space.
    encoded, chunks = line.encode("utf-8"), []
    while len(encoded) > 75:
        cut = 75 if not chunks else 74
        while cut > 0 and (encoded[cut] & 0xC0) == 0x80:  # don't split a UTF-8 sequence
            cut -= 1
        chunks.append(encoded[:cut])
        encoded = encoded[cut:]
    chunks.append(encoded)
    return b"\r\n ".join(chunks).decode("utf-8")


@bp.route("/meetings/<int:meeting_id>.ics")
@login_required
def meeting_ics(meeting_id):
    """A single-event calendar file for "Add to calendar".

    DTSTART/DTEND are written as *floating* local times (no TZID, no Z): Meeting.starts_at is
    a wall-clock time in the club's timezone, and a floating time shows at that same wall-clock
    time in whatever calendar app opens it -- right for a club that meets in one place, and it
    avoids shipping a VTIMEZONE block that some clients (Outlook) are picky about.
    """
    meeting = Meeting.query.get_or_404(meeting_id)
    book = meeting.book
    description = f"Discussing {book.name} by {book.author}."
    if meeting.notes:
        description += "\n\n" + meeting.notes
    description += "\n\n" + url_for("books.book_detail", book_id=book.id, _external=True)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Spine Busters Book Club//sb-bookclub-app//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:meeting-{meeting.id}@sb-bookclub-app",
        f"DTSTAMP:{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}",
        f"DTSTART:{meeting.starts_at:%Y%m%dT%H%M%S}",
        f"DTEND:{meeting.starts_at + timedelta(hours=2):%Y%m%dT%H%M%S}",
        f"SUMMARY:{_ics_text('Book club: ' + book.name)}",
        f"DESCRIPTION:{_ics_text(description)}",
    ]
    if meeting.location:
        lines.append(f"LOCATION:{_ics_text(meeting.location)}")
    lines += ["END:VEVENT", "END:VCALENDAR"]
    body = "\r\n".join(_ics_fold(line) for line in lines) + "\r\n"
    return Response(
        body,
        mimetype="text/calendar",
        headers={"Content-Disposition": f'attachment; filename="book-club-{meeting.starts_at:%Y-%m-%d}.ics"'},
    )


# ---------- Quotes ----------

@bp.route("/<int:book_id>/quotes", methods=["POST"])
@login_required
def add_quote(book_id):
    book = Book.query.get_or_404(book_id)
    form = QuoteForm()
    if form.validate_on_submit():
        db.session.add(Quote(
            book_id=book.id,
            member_id=current_user.id,
            text=form.text.data.strip(),
            page=(form.page.data or "").strip() or None,
        ))
        db.session.commit()
        flash("Quote saved.", "success")
    else:
        _flash_form_errors(form)
    return redirect(url_for("books.book_detail", book_id=book.id, _anchor="quotes"))


@bp.route("/quotes/<int:quote_id>/delete", methods=["POST"])
@login_required
def delete_quote(quote_id):
    if not DeleteForm().validate_on_submit():
        abort(400)
    quote = Quote.query.get_or_404(quote_id)
    # Whoever saved it, or an admin -- same shape as book edit/delete permissions.
    if quote.member_id != current_user.id and not current_user.is_admin:
        abort(403)
    book_id = quote.book_id
    db.session.delete(quote)
    db.session.commit()
    flash("Quote removed.", "success")
    # The club-wide quotes page posts back here too; only follow a same-site relative path.
    next_url = request.form.get("next", "")
    if next_url.startswith("/") and not next_url.startswith("//"):
        return redirect(next_url)
    return redirect(url_for("books.book_detail", book_id=book_id, _anchor="quotes"))


@bp.route("/quotes")
@login_required
def quotes():
    all_quotes = Quote.query.order_by(Quote.created_at.desc()).all()
    return render_template("books/quotes.html", quotes=all_quotes, delete_form=DeleteForm())


# ---------- Year in review ----------

def _review_years():
    """Start years that have at least one finished or abandoned book, newest first -- the
    same year a book is grouped under on the shelf page (_group_by_year)."""
    books = Book.query.filter(Book.status.in_([BookStatus.FINISHED, BookStatus.ABANDONED])).all()
    return sorted({b.reading_start_date.year for b in books if b.reading_start_date}, reverse=True)


def _year_review(year):
    books = [
        b for b in Book.query.all()
        if b.reading_start_date and b.reading_start_date.year == year
        and b.status in (BookStatus.FINISHED, BookStatus.ABANDONED)
    ]
    finished = [b for b in books if b.is_finished]
    rated = [b for b in finished if b.ratings]
    by_avg = sorted(rated, key=lambda b: b.average_rating, reverse=True)

    # Spread of opinion: population std-dev of the scores, only for books with 2+ ratings.
    divisive = sorted(
        ((b, pstdev([r.score for r in b.ratings])) for b in rated if len(b.ratings) >= 2),
        key=lambda pair: pair[1], reverse=True,
    )
    divisive = [pair for pair in divisive if pair[1] > 0][:3]

    # Per-member highlights -- members only, admin accounts aren't readers.
    reviews = [r for b in finished for r in b.ratings if not r.member.is_admin]
    by_member = {}
    for r in reviews:
        by_member.setdefault(r.member, []).append(r)
    reviewers = sorted(
        ({"member": m, "count": len(rs), "avg": sum(r.score for r in rs) / len(rs)} for m, rs in by_member.items()),
        key=lambda row: (-row["count"], row["member"].display_name.lower()),
    )
    scored = [row for row in reviewers if row["count"] >= 2]
    most_generous = max(scored, key=lambda row: row["avg"]) if scored else None
    toughest_critic = min(scored, key=lambda row: row["avg"]) if len(scored) >= 2 else None

    # Taste twins: for each member, the other member whose scores are closest on average
    # (mean absolute difference) across the books they both rated this year -- 2+ shared books.
    scores = {m: {r.book_id: r.score for r in rs} for m, rs in by_member.items()}
    pair_diffs = {}
    for a, b in combinations(scores, 2):
        shared = scores[a].keys() & scores[b].keys()
        if len(shared) >= 2:
            pair_diffs[(a, b)] = (sum(abs(scores[a][k] - scores[b][k]) for k in shared) / len(shared), len(shared))
    twins = []
    for m in sorted(scores, key=lambda m: m.display_name.lower()):
        candidates = [
            (b if a == m else a, diff, n)
            for (a, b), (diff, n) in pair_diffs.items() if m in (a, b)
        ]
        if candidates:
            other, diff, n = min(candidates, key=lambda c: (c[1], -c[2], c[0].display_name.lower()))
            twins.append({"member": m, "twin": other, "diff": diff, "shared": n})

    picks = Counter(b.picked_by for b in books if b.picked_by and not b.picked_by.is_admin)
    year_quotes = [q for b in books for q in b.quotes]

    return {
        "year": year,
        "books": sorted(books, key=lambda b: b.reading_start_date),
        "finished": finished,
        "abandoned": [b for b in books if not b.is_finished],
        "review_count": len(reviews),
        "club_avg": sum(b.average_rating for b in rated) / len(rated) if rated else None,
        "most_loved": by_avg[:3],
        "toughest_read": by_avg[-1] if len(by_avg) >= 2 else None,
        "divisive": divisive,
        "reviewers": reviewers,
        "most_generous": most_generous,
        "toughest_critic": toughest_critic,
        "twins": twins,
        "picks": sorted(picks.items(), key=lambda kv: (-kv[1], kv[0].display_name.lower())),
        "quote": max(year_quotes, key=lambda q: q.created_at) if year_quotes else None,
        "quote_count": len(year_quotes),
    }


@bp.route("/year")
@bp.route("/year/<int:year>")
@login_required
def year_in_review(year=None):
    years = _review_years()
    if year is None:
        if not years:
            return render_template("books/year.html", review=None, years=[])
        return redirect(url_for("books.year_in_review", year=years[0]))
    if year not in years:
        abort(404)
    return render_template("books/year.html", review=_year_review(year), years=years)
