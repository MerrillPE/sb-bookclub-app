from datetime import date

from app.models import Book, Member


def pick_rotation():
    """Non-admin members in the order they're due to pick the next book, as a list of
    (member, date of their most recent pick or None).

    There's no stored rotation -- it's derived from history: members who have never picked
    come first (alphabetically), then everyone else by how long ago their latest pick was,
    oldest first. A pick's date is the book's reading_start_date, falling back to the date it
    was added, so a book picked but not started yet (To Be Read) still counts as a turn taken.
    Admin accounts aren't reading members and are never in the rotation (same as
    _picked_by_choices() in app/books/routes.py).
    """
    last_pick = {}
    for book in Book.query.filter(Book.picked_by_id.isnot(None)).all():
        picked_on = book.reading_start_date or (book.created_at.date() if book.created_at else date.min)
        if picked_on > last_pick.get(book.picked_by_id, date.min):
            last_pick[book.picked_by_id] = picked_on

    members = Member.query.filter_by(is_admin=False).all()
    return sorted(
        ((m, last_pick.get(m.id)) for m in members),
        key=lambda pair: (pair[1] is not None, pair[1] or date.min, pair[0].display_name.lower()),
    )
