"""Bylaws text format + parser.

Admins edit the bylaws as one block of plain text (see admin/bylaws.html), stored as a
BylawsRevision row per save. The format is deliberately tiny so it needs no Markdown library:

    # Article title
    First clause, on one line.
    Second clause.

    # Next article
    ...

A line starting with "# " starts a new article; every other non-blank line is one clause
(numbered 1.1, 1.2, ... on the page). Lines before the first heading become a preamble.
"""
import re

# Shown until an admin saves the first revision.
DEFAULT_BYLAWS_TEXT = """\
# Name & purpose
The club shall be known as the Spine Busters Book Club ("the club").
The club exists to read books together, meet to talk about them, and keep an honest record of what its members thought.

# Membership
Membership is by invitation. A new member joins by registering with an invite issued by an administrator.
Any member may suggest someone to invite; the administrator issues the invite once the club has had a chance to weigh in.
A member may leave at any time by telling an administrator. Their past ratings, quotes, and picks stay on the shelf as part of the club's history.

# Administration
The club shall have at least one administrator, who manages invites, password resets, and corrections to the shelf.
The administrator account is for club management only and does not take part in the pick rotation or club statistics.
Administrators may edit or remove content that breaks these bylaws, and should tell the affected member when they do.

# Picking books
Members take turns choosing the club's next book, following the pick rotation shown on the Members page: anyone who has not picked yet goes first, then whoever picked longest ago.
The member whose turn it is should announce their pick at or before the meeting for the current book.
A member may pass their turn; it then moves to the next person in the rotation.

# Meetings
Each book shall have at least one meeting.
Hosting rotates through the members in turn, regardless of who picked the book. The hosting rotation is separate from the pick rotation.
The host sets the time and place.
A member may swap hosting turns with another member, provided both agree.
Meetings should be scheduled at least one week in advance so members can plan around them.
Members who haven't finished the book are welcome to attend. Spoilers are fair game at the meeting itself.

# Ratings & reviews
After finishing a book, each member is expected to rate it on the site from 1 to 5 stars (half stars allowed). Adding a short comment is optional.
Ratings are a member's own honest opinion. Disagreeing is encouraged; disparaging other members is not.
Members may change or delete their own rating at any time.

# Finishing books
Every member is expected to finish the chosen book.
The club stops reading a book only if a majority of members vote to end it. Any member may call for that vote.
A book the club votes to stop reading stays on the shelf marked "DNF" rather than being deleted.

# Conduct
Members shall treat one another with respect, in meetings and on the site.
What is said at meetings stays among members unless the speaker is happy for it to be shared.

# Amendments
Any member may propose an amendment to these bylaws at a meeting.
An amendment is adopted when a majority of the members present agree to it.
An administrator updates this page once an amendment is adopted.
"""


def _slugify(title):
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "article"


def parse_bylaws(text):
    """Returns (preamble, articles): preamble is a list of lines before the first heading;
    each article is {"id": <unique anchor slug>, "title": str, "clauses": [str, ...]}."""
    preamble, articles, seen_ids = [], [], set()
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("# "):
            title = line[2:].strip()
            slug = base = _slugify(title)
            n = 2
            while slug in seen_ids:  # two articles with the same title still get distinct anchors
                slug, n = f"{base}-{n}", n + 1
            seen_ids.add(slug)
            articles.append({"id": slug, "title": title, "clauses": []})
        elif articles:
            articles[-1]["clauses"].append(line)
        else:
            preamble.append(line)
    return preamble, articles
