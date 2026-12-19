"""Addresses of the app's own pages, built in one place.

Used by the chat assistant (it returns links, never makes up URLs) and
available to emails. A link either opens a list with filters applied
(`list_url`) or opens a list with one item highlighted (`entity_url`, using
`?focus=<id>`). What the page does with the parameters is in
app/web/deeplinks.py and static/focus.js; a link to something the viewer can't
see simply shows the normal page.

`is_safe_internal_url` is the allow-list for links that come from untrusted
text (a model's reply): it accepts only paths of our own known pages.
"""

import re
import uuid
from typing import Optional
from urllib.parse import urlencode, urlsplit

# view -> (path, the query parameters it understands)
LIST_VIEWS: dict[str, tuple[str, frozenset[str]]] = {
    "rocks": ("/rocks", frozenset({"status", "quarter", "owner", "team"})),
    "todos": ("/todos", frozenset({"status", "owner", "overdue", "team"})),
    "issues": ("/issues", frozenset({"status", "q", "team"})),
    "meetings": ("/meetings", frozenset({"status", "from", "to", "team"})),
    "scorecards": ("/scorecards", frozenset({"team"})),
    "seats": ("/seats", frozenset({"team"})),
    "vto": ("/vto", frozenset({"team"})),
    "activity": ("/activity", frozenset()),
}

# kind of item -> the list page it is highlighted on
ENTITY_VIEWS = {
    "rock": "/rocks",
    "todo": "/todos",
    "issue": "/issues",
    "meeting": "/meetings",
    "seat": "/seats",
    "user": "/users",
    "team": "/teams",
}

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_SAFE_PATH = re.compile(
    r"^/(?:"
    r"|rocks|todos|issues|meetings|seats|users|teams|vto|activity|scorecards"
    rf"|scorecards/{_UUID}"
    r")$"
)


def _with_query(path: str, params: dict[str, object]) -> str:
    clean = {k: str(v) for k, v in params.items() if v is not None and str(v) != ""}
    return f"{path}?{urlencode(clean)}" if clean else path


def list_url(view: str, **filters: object) -> str:
    """A list page with filters applied, e.g. list_url("rocks", status="off_track").

    Raises ValueError for a view or filter the app doesn't know, so a typo can't
    quietly produce a link that shows everything.
    """
    try:
        path, allowed = LIST_VIEWS[view]
    except KeyError:
        raise ValueError(f"unknown view {view!r}") from None
    unknown = set(filters) - allowed
    if unknown:
        raise ValueError(f"{view} has no filter {sorted(unknown)}")
    return _with_query(path, filters)


def entity_url(kind: str, item_id: uuid.UUID | str) -> str:
    """The list page that holds this item, scrolled to it and highlighted."""
    try:
        path = ENTITY_VIEWS[kind]
    except KeyError:
        raise ValueError(f"unknown kind {kind!r}") from None
    return _with_query(path, {"focus": item_id})


def scorecard_url(
    scorecard_id: uuid.UUID | str,
    measurable_id: Optional[uuid.UUID | str] = None,
    week: Optional[int] = None,
) -> str:
    """A scorecard, optionally highlighting one measurable (and one week of it)."""
    return _with_query(
        f"/scorecards/{scorecard_id}",
        {"measurable": measurable_id, "week": week if measurable_id else None},
    )


def is_safe_internal_url(url: str) -> bool:
    """True only for a relative link to one of our own pages.

    No scheme, no host, no protocol-relative `//`, no backslash tricks. The query
    string is not inspected: the pages ignore parameters they don't know.
    """
    if not url or not url.startswith("/") or url.startswith("//") or "\\" in url:
        return False
    if any(ord(c) < 32 for c in url):
        return False
    parts = urlsplit(url)
    if parts.scheme or parts.netloc or parts.fragment:
        return False
    return bool(_SAFE_PATH.match(parts.path))
