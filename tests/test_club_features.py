"""Meetings, quotes, year in review, and the meeting-time template filters."""
from datetime import datetime, timedelta

import pytest

from app.extensions import db
from app.models import Book, BookStatus, Meeting, Quote
from conftest import d, login, make_book, make_member, make_rating


@pytest.fixture
def alice(client):
    alice = make_member("alice")
    login(client, alice)
    return alice


def context_for(captured_templates, name):
    return next(ctx for tmpl, ctx in reversed(captured_templates) if tmpl == name)


def flashes(client):
    with client.session_transaction() as session:
        return [msg for _, msg in session.get("_flashes", [])]


def make_meeting(book, by, starts_at, location=None, notes=None):
    meeting = Meeting(book_id=book.id, starts_at=starts_at, location=location, notes=notes, created_by_id=by.id)
    db.session.add(meeting)
    db.session.commit()
    return meeting


def make_quote(book, member, text="A line.", page=None, created_at=None):
    quote = Quote(book_id=book.id, member_id=member.id, text=text, page=page)
    if created_at:
        quote.created_at = created_at
    db.session.add(quote)
    db.session.commit()
    return quote


# ---------- Meetings ----------

def test_picker_adds_meeting(client, alice):
    book = make_book(alice)
    resp = client.post(f"/books/{book.id}/meetings", data={
        "starts_at": "2026-10-08T19:00", "location": "Alice's place", "notes": "",
    })
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith(f"/books/{book.id}#meetings")
    meeting = Meeting.query.one()
    assert meeting.starts_at == datetime(2026, 10, 8, 19, 0)
    assert meeting.location == "Alice's place"
    assert meeting.notes is None  # blank optional fields are stored as NULL, not ""
    assert meeting.created_by_id == alice.id


def test_admin_can_add_meeting_to_anyones_book(client):
    admin = make_member("admin", is_admin=True)
    book = make_book(make_member("bob"))
    login(client, admin)
    client.post(f"/books/{book.id}/meetings", data={"starts_at": "2026-10-08T19:00"})
    assert Meeting.query.count() == 1


def test_non_picker_cannot_add_meeting(client, alice):
    book = make_book(make_member("bob"))
    assert client.post(f"/books/{book.id}/meetings", data={"starts_at": "2026-10-08T19:00"}).status_code == 403
    assert Meeting.query.count() == 0


def test_invalid_meeting_flashes_errors(client, alice):
    book = make_book(alice)
    client.post(f"/books/{book.id}/meetings", data={"starts_at": "not a date"})
    assert Meeting.query.count() == 0
    assert flashes(client)


def test_add_meeting_to_missing_book_is_404(client, alice):
    assert client.post("/books/999/meetings", data={"starts_at": "2026-10-08T19:00"}).status_code == 404


def test_picker_deletes_meeting(client, alice):
    meeting = make_meeting(make_book(alice), alice, datetime(2026, 10, 8, 19))
    assert client.post(f"/books/meetings/{meeting.id}/delete").status_code == 302
    assert Meeting.query.count() == 0


def test_non_picker_cannot_delete_meeting(client, alice):
    bob = make_member("bob")
    meeting = make_meeting(make_book(bob), bob, datetime(2026, 10, 8, 19))
    assert client.post(f"/books/meetings/{meeting.id}/delete").status_code == 403
    assert Meeting.query.count() == 1


def test_meetings_cascade_delete_with_book(client, alice):
    book = make_book(alice, status=BookStatus.TO_BE_READ)
    make_meeting(book, alice, datetime(2026, 10, 8, 19))
    client.post(f"/books/{book.id}/delete")
    assert Book.query.count() == 0
    assert Meeting.query.count() == 0


def test_upcoming_meetings_keep_tonights_meeting(app, monkeypatch):
    alice = make_member("alice")
    book = make_book(alice)
    now = datetime(2026, 10, 8, 20, 0)
    monkeypatch.setattr("app.models.club_now", lambda: now)
    make_meeting(book, alice, now - timedelta(days=7))           # last week: gone
    tonight = make_meeting(book, alice, now - timedelta(hours=1))  # started an hour ago: still shown
    later = make_meeting(book, alice, now + timedelta(days=7))
    assert book.upcoming_meetings == [tonight, later]
    assert book.next_meeting == tonight


def test_next_meeting_is_none_without_upcoming(app):
    assert make_book(make_member("alice")).next_meeting is None


def test_meeting_ics(client, alice):
    book = make_book(alice, name="Dune, Part One", author="Frank Herbert")
    meeting = make_meeting(book, alice, datetime(2026, 10, 8, 19, 30), location="Bob's; upstairs",
                           notes="Bring snacks.\nAnd opinions.")
    resp = client.get(f"/books/meetings/{meeting.id}.ics")
    assert resp.status_code == 200
    assert resp.mimetype == "text/calendar"
    assert 'filename="book-club-2026-10-08.ics"' in resp.headers["Content-Disposition"]
    body = resp.get_data(as_text=True)
    assert body.endswith("\r\n")
    unfolded = body.replace("\r\n ", "")
    assert "DTSTART:20261008T193000\r\n" in unfolded  # floating time: no Z, no TZID
    assert "DTEND:20261008T213000\r\n" in unfolded
    assert "SUMMARY:Book club: Dune\\, Part One\r\n" in unfolded
    assert "LOCATION:Bob's\\; upstairs\r\n" in unfolded
    assert "Bring snacks.\\nAnd opinions." in unfolded


def test_meeting_ics_without_location_and_long_lines_fold(client, alice):
    notes = "Les misérables " * 20  # multibyte characters, well past 75 octets
    meeting = make_meeting(make_book(alice), alice, datetime(2026, 10, 8, 19), notes=notes.strip())
    body = client.get(f"/books/meetings/{meeting.id}.ics").get_data(as_text=True)
    assert "LOCATION" not in body
    for line in body.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75
    assert notes.strip() in body.replace("\r\n ", "")


def test_meeting_ics_missing_is_404(client, alice):
    assert client.get("/books/meetings/999.ics").status_code == 404


def test_detail_page_shows_meetings_and_quotes(client, alice, captured_templates):
    book = make_book(alice)
    make_meeting(book, alice, datetime(2999, 1, 1, 19), location="Somewhere")
    make_quote(book, alice, "Fear is the mind-killer.", page="8")
    resp = client.get(f"/books/{book.id}")
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "Somewhere" in html
    assert "Fear is the mind-killer." in html


# ---------- Quotes ----------

def test_add_quote(client, alice):
    book = make_book(make_member("bob"))  # any member can save a quote, not just the picker
    resp = client.post(f"/books/{book.id}/quotes", data={"text": "  So it goes.  ", "page": "  "})
    assert resp.headers["Location"].endswith(f"/books/{book.id}#quotes")
    quote = Quote.query.one()
    assert quote.text == "So it goes."
    assert quote.page is None
    assert quote.member_id == alice.id


def test_add_quote_requires_text(client, alice):
    book = make_book(alice)
    client.post(f"/books/{book.id}/quotes", data={"text": "", "page": "4"})
    assert Quote.query.count() == 0
    assert flashes(client)


def test_add_quote_to_missing_book_is_404(client, alice):
    assert client.post("/books/999/quotes", data={"text": "x"}).status_code == 404


def test_saver_deletes_own_quote(client, alice):
    quote = make_quote(make_book(alice), alice)
    resp = client.post(f"/books/quotes/{quote.id}/delete")
    assert resp.headers["Location"].endswith("#quotes")
    assert Quote.query.count() == 0


def test_admin_deletes_any_quote(client):
    bob = make_member("bob")
    quote = make_quote(make_book(bob), bob)
    login(client, make_member("admin", is_admin=True))
    client.post(f"/books/quotes/{quote.id}/delete")
    assert Quote.query.count() == 0


def test_cannot_delete_someone_elses_quote(client, alice):
    bob = make_member("bob")
    quote = make_quote(make_book(bob), bob)
    assert client.post(f"/books/quotes/{quote.id}/delete").status_code == 403
    assert Quote.query.count() == 1


def test_delete_quote_follows_relative_next_only(client, alice):
    book = make_book(alice)
    first, second = make_quote(book, alice), make_quote(book, alice)
    resp = client.post(f"/books/quotes/{first.id}/delete", data={"next": "/books/quotes"})
    assert resp.headers["Location"].endswith("/books/quotes")
    resp = client.post(f"/books/quotes/{second.id}/delete", data={"next": "//evil.example/"})
    assert "evil" not in resp.headers["Location"]
    assert resp.headers["Location"].endswith("#quotes")


def test_cannot_delete_book_with_quotes(client, alice):
    book = make_book(alice, status=BookStatus.TO_BE_READ)
    make_quote(book, alice)
    client.post(f"/books/{book.id}/delete")
    assert Book.query.count() == 1


def test_quotes_page_newest_first(client, alice, captured_templates):
    book = make_book(alice)
    old = make_quote(book, alice, "Old", created_at=datetime(2026, 1, 1))
    new = make_quote(book, alice, "New", created_at=datetime(2026, 6, 1))
    assert client.get("/books/quotes").status_code == 200
    assert context_for(captured_templates, "books/quotes.html")["quotes"] == [new, old]


def test_profile_lists_members_quotes(client, alice, captured_templates):
    quote = make_quote(make_book(alice), alice)
    client.get(f"/members/{alice.id}")
    assert context_for(captured_templates, "members/profile.html")["quotes"] == [quote]


# ---------- Year in review ----------

def test_year_with_no_books_renders_empty_state(client, alice, captured_templates):
    assert client.get("/books/year").status_code == 200
    ctx = context_for(captured_templates, "books/year.html")
    assert ctx["review"] is None and ctx["years"] == []


def test_year_redirects_to_latest_and_404s_unknown(client, alice):
    make_book(alice, start=d(2024, 3))
    make_book(alice, start=d(2025, 3))
    make_book(alice, start=d(2027, 3), status=BookStatus.TO_BE_READ)  # not finished: no review year
    assert client.get("/books/year").headers["Location"].endswith("/books/year/2025")
    assert client.get("/books/year/2027").status_code == 404


def test_year_review_awards(client, alice, captured_templates):
    bob = make_member("bob")
    admin = make_member("admin", is_admin=True)
    b1 = make_book(alice, name="Loved but split", start=d(2025, 1))
    b2 = make_book(bob, name="Agreed on", start=d(2025, 2))
    b3 = make_book(admin, name="Slog", start=d(2025, 3))
    dnf = make_book(alice, name="Gave up", start=d(2025, 4), status=BookStatus.ABANDONED)
    make_book(alice, name="Other year", start=d(2024, 1))
    for book, a, b in [(b1, 5.0, 3.0), (b2, 4.0, 4.0), (b3, 2.0, 1.0)]:
        make_rating(book, alice, a)
        make_rating(book, bob, b)
    make_quote(b1, alice, "older", created_at=datetime(2025, 1, 5))
    latest = make_quote(b2, bob, "newer", created_at=datetime(2025, 2, 5))

    client.get("/books/year/2025")
    ctx = context_for(captured_templates, "books/year.html")
    review = ctx["review"]
    assert ctx["years"] == [2025, 2024]
    assert review["books"] == [b1, b2, b3, dnf]
    assert review["abandoned"] == [dnf]
    assert review["review_count"] == 6
    assert review["club_avg"] == pytest.approx((4 + 4 + 1.5) / 3)
    assert review["most_loved"] == [b1, b2, b3]
    assert review["toughest_read"] == b3
    assert [(b, round(s, 2)) for b, s in review["divisive"]] == [(b1, 1.0), (b3, 0.5)]  # b2 has no spread
    assert [r["member"] for r in review["reviewers"]] == [alice, bob]
    assert review["most_generous"]["member"] == alice
    assert review["toughest_critic"]["member"] == bob
    assert [(t["member"], t["twin"], t["diff"], t["shared"]) for t in review["twins"]] == [
        (alice, bob, 1.0, 3), (bob, alice, 1.0, 3),
    ]
    assert dict(review["picks"]) == {alice: 2, bob: 1}  # admin picks don't count
    assert review["quote"] == latest and review["quote_count"] == 2


def test_year_review_needs_enough_data_for_awards(client, alice, captured_templates):
    make_rating(make_book(alice, start=d(2025, 1)), alice, 4.0)
    client.get("/books/year/2025")
    review = context_for(captured_templates, "books/year.html")["review"]
    assert review["toughest_read"] is None    # needs 2+ rated books
    assert review["most_generous"] is None    # needs 2+ reviews from someone
    assert review["toughest_critic"] is None
    assert review["divisive"] == [] and review["twins"] == []
    assert review["quote"] is None


def test_year_review_with_no_ratings(client, alice, captured_templates):
    make_book(alice, start=d(2025, 1))
    client.get("/books/year/2025")
    assert context_for(captured_templates, "books/year.html")["review"]["club_avg"] is None


# ---------- Rotation + filters ----------

def test_members_page_shows_rotation(client, alice, captured_templates):
    bob = make_member("bob")
    make_book(alice, start=d(2025, 1))
    client.get("/members/")
    rotation = context_for(captured_templates, "members/index.html")["rotation"]
    assert [m for m, _ in rotation] == [bob, alice]  # never-picked first


def test_meeting_time_filter(app):
    meeting_time = app.jinja_env.filters["meeting_time"]
    assert meeting_time(datetime(2026, 10, 8, 19, 5)) == "Thu, Oct 8 · 7:05 PM"
    assert meeting_time(datetime(2026, 10, 8, 0, 30)) == "Thu, Oct 8 · 12:30 AM"


@pytest.mark.parametrize("days, label", [
    (0, "Today"), (1, "Tomorrow"), (5, "In 5 days"), (-1, "Yesterday"), (-3, "3 days ago"),
])
def test_countdown_filter(app, monkeypatch, days, label):
    now = datetime(2026, 10, 8, 12)
    monkeypatch.setattr("app.club_time.club_now", lambda: now)
    assert app.jinja_env.filters["countdown"](now + timedelta(days=days)) == label


def test_club_now_uses_configured_timezone(app):
    from app.club_time import club_now
    app.config["CLUB_TIMEZONE"] = "Pacific/Kiritimati"  # UTC+14
    kiritimati = club_now()
    app.config["CLUB_TIMEZONE"] = "Pacific/Pago_Pago"   # UTC-11
    assert kiritimati.tzinfo is None
    assert round((kiritimati - club_now()).total_seconds() / 3600) == 25


def test_model_reprs(app):
    alice = make_member("alice")
    book = make_book(alice, name="Dune")
    meeting = make_meeting(book, alice, datetime(2026, 10, 8, 19))
    quote = make_quote(book, alice)
    assert repr(book) == "<Book Dune>"
    assert "starts_at=2026-10-08 19:00:00" in repr(meeting)
    assert repr(quote) == f"<Quote book={book.id} member={alice.id}>"
