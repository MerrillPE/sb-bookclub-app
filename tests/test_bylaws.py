"""The bylaws page, its plain-text format, and admin editing with revision history."""
from datetime import datetime

import pytest

from app.bylaws import DEFAULT_BYLAWS_TEXT, parse_bylaws
from app.extensions import db
from app.models import BylawsRevision
from conftest import login, make_member


def context_for(captured_templates, name):
    return next(ctx for tmpl, ctx in reversed(captured_templates) if tmpl == name)


@pytest.fixture
def admin(client):
    admin = make_member("admin", is_admin=True)
    login(client, admin)
    return admin


def make_revision(text, by, created_at=None):
    revision = BylawsRevision(text=text, created_by_id=by.id)
    if created_at:
        revision.created_at = created_at
    db.session.add(revision)
    db.session.commit()
    return revision


# ---------- parse_bylaws ----------

def test_parse_articles_clauses_and_preamble():
    preamble, articles = parse_bylaws("Welcome.\n\n# Meetings\nWe meet.\n  Monthly.  \n\n# Conduct\nBe kind.\n")
    assert preamble == ["Welcome."]
    assert articles == [
        {"id": "meetings", "title": "Meetings", "clauses": ["We meet.", "Monthly."]},
        {"id": "conduct", "title": "Conduct", "clauses": ["Be kind."]},
    ]


def test_parse_gives_duplicate_and_symbol_titles_unique_anchors():
    _, articles = parse_bylaws("# Ratings & reviews\n# Ratings & reviews\n# Ratings & reviews\n# !!!\n")
    assert [a["id"] for a in articles] == ["ratings-reviews", "ratings-reviews-2", "ratings-reviews-3", "article"]


def test_parse_handles_empty_text():
    assert parse_bylaws(None) == ([], [])
    assert parse_bylaws("#NoSpace is a clause-less preamble line") == (["#NoSpace is a clause-less preamble line"], [])


def test_default_text_parses():
    preamble, articles = parse_bylaws(DEFAULT_BYLAWS_TEXT)
    assert preamble == []
    assert articles and all(a["clauses"] for a in articles)


# ---------- /bylaws ----------

def test_bylaws_requires_login(client):
    assert client.get("/bylaws").status_code == 302


def test_bylaws_shows_default_until_first_save(client, captured_templates):
    login(client, make_member("alice"))
    resp = client.get("/bylaws")
    ctx = context_for(captured_templates, "bylaws.html")
    assert resp.status_code == 200
    assert ctx["current"] is None
    assert ctx["articles"] == parse_bylaws(DEFAULT_BYLAWS_TEXT)[1]
    assert "Edit bylaws" not in resp.get_data(as_text=True)  # members can't edit


def test_bylaws_shows_latest_revision(client, admin, captured_templates):
    make_revision("# Old\nOld rule.\n", admin, created_at=datetime(2026, 1, 1))
    latest = make_revision("Intro.\n# New\nNew rule.\n", admin, created_at=datetime(2026, 6, 1))
    html = client.get("/bylaws").get_data(as_text=True)
    ctx = context_for(captured_templates, "bylaws.html")
    assert ctx["current"] == latest
    assert ctx["preamble"] == ["Intro."]
    assert "New rule." in html and "Old rule." not in html
    assert "Last amended Jun 1, 2026" in html
    assert "Edit bylaws" in html


# ---------- /admin/bylaws ----------

def test_editor_is_admin_only(client):
    login(client, make_member("alice"))
    assert client.get("/admin/bylaws").status_code == 403
    assert client.post("/admin/bylaws", data={"text": "# Hijack\nNo.\n"}).status_code == 403
    assert BylawsRevision.query.count() == 0


def test_editor_prefills_default_text(client, admin, captured_templates):
    assert client.get("/admin/bylaws").status_code == 200
    ctx = context_for(captured_templates, "admin/bylaws.html")
    assert ctx["form"].text.data == DEFAULT_BYLAWS_TEXT
    assert ctx["revisions"] == [] and ctx["loaded"] is None


def test_save_creates_revision_with_normalised_text(client, admin):
    resp = client.post("/admin/bylaws", data={"text": "\r\n# Meetings\r\nWe meet monthly.\r\n\r\n"})
    assert resp.headers["Location"].endswith("/bylaws")
    revision = BylawsRevision.query.one()
    assert revision.text == "# Meetings\nWe meet monthly.\n"
    assert revision.created_by_id == admin.id


def test_saving_unchanged_text_adds_no_revision(client, admin):
    make_revision("# Meetings\nWe meet monthly.\n", admin)
    client.post("/admin/bylaws", data={"text": "# Meetings\r\nWe meet monthly."})
    assert BylawsRevision.query.count() == 1


def test_save_needs_an_article_heading(client, admin):
    resp = client.post("/admin/bylaws", data={"text": "Just some text."})
    assert resp.status_code == 200
    assert "Add at least one article heading" in resp.get_data(as_text=True)
    assert BylawsRevision.query.count() == 0


def test_load_old_revision_into_editor(client, admin, captured_templates):
    old = make_revision("# Old\nOld rule.\n", admin, created_at=datetime(2026, 1, 1))
    new = make_revision("# New\nNew rule.\n", admin, created_at=datetime(2026, 6, 1))
    client.get(f"/admin/bylaws?revision={old.id}")
    ctx = context_for(captured_templates, "admin/bylaws.html")
    assert ctx["loaded"] == old
    assert ctx["form"].text.data == old.text
    assert ctx["revisions"] == [new, old]


def test_load_missing_revision_is_404(client, admin):
    assert client.get("/admin/bylaws?revision=999").status_code == 404


def test_revision_repr(app):
    admin = make_member("admin", is_admin=True)
    revision = make_revision("# A\nB\n", admin)
    assert repr(revision) == f"<BylawsRevision {revision.id} by={admin.id}>"
