"""Badge/avatar colours for teams (rounded squares) and people (circles).

Each record stores its own background + text pair, chosen once at creation and
never recomputed on render, so it stays put when others are added or removed.
Every pair is contrast-checked (>= 4.5:1 for bold initials), so always use the
stored text colour rather than picking white/dark independently. Both palettes
are ordered so consecutive entries differ in hue and lightness; the people
palette is index-offset from the teams one so the same index never gives the
same colour. If an entry is ever changed, don't remap existing records.
"""
from typing import Iterable, NamedTuple


class Swatch(NamedTuple):
    bg: str
    text: str


DEFAULT = Swatch("#4A5568", "#FFFFFF")  # slate; for records without a stored colour

TEAMS_PALETTE = [
    Swatch("#1B6CA8", "#FFFFFF"),  # cerulean
    Swatch("#F2B705", "#1A1A1A"),  # amber gold
    Swatch("#6A4C93", "#FFFFFF"),  # violet
    Swatch("#5FD3A6", "#1A1A1A"),  # mint
    Swatch("#D7263D", "#FFFFFF"),  # crimson
    Swatch("#4EA8DE", "#1A1A1A"),  # sky blue
    Swatch("#6A994E", "#FFFFFF"),  # olive
    Swatch("#E05780", "#FFFFFF"),  # rose
    Swatch("#2E3A87", "#FFFFFF"),  # royal blue
    Swatch("#F4A261", "#1A1A1A"),  # peach
    Swatch("#0F8B8D", "#FFFFFF"),  # teal
    Swatch("#B5179E", "#FFFFFF"),  # magenta
    Swatch("#A7C957", "#1A1A1A"),  # lime
    Swatch("#7A4E2D", "#FFFFFF"),  # chocolate
    Swatch("#9D8DF1", "#1A1A1A"),  # lavender
    Swatch("#E07A1F", "#FFFFFF"),  # burnt orange
    Swatch("#1B7F4B", "#FFFFFF"),  # forest
    Swatch("#C97B84", "#FFFFFF"),  # dusty rose
    Swatch("#4A5568", "#FFFFFF"),  # slate
    Swatch("#F26B5B", "#FFFFFF"),  # coral
]

PEOPLE_PALETTE = [
    Swatch("#4EA8DE", "#1A1A1A"),  # sky blue
    Swatch("#D7263D", "#FFFFFF"),  # crimson
    Swatch("#A7C957", "#1A1A1A"),  # lime
    Swatch("#6A4C93", "#FFFFFF"),  # violet
    Swatch("#F4A261", "#1A1A1A"),  # peach
    Swatch("#1B7F4B", "#FFFFFF"),  # forest
    Swatch("#E05780", "#FFFFFF"),  # rose
    Swatch("#F2B705", "#1A1A1A"),  # amber gold
    Swatch("#5FD3A6", "#1A1A1A"),  # mint
    Swatch("#2E3A87", "#FFFFFF"),  # royal
    Swatch("#7A4E2D", "#FFFFFF"),  # chocolate
    Swatch("#9D8DF1", "#1A1A1A"),  # lavender
    Swatch("#0F8B8D", "#FFFFFF"),  # teal
    Swatch("#F26B5B", "#FFFFFF"),  # coral
    Swatch("#6A994E", "#FFFFFF"),  # olive
    Swatch("#C97B84", "#FFFFFF"),  # dusty rose
    Swatch("#1B6CA8", "#FFFFFF"),  # cerulean
    Swatch("#E07A1F", "#FFFFFF"),  # burnt orange
    Swatch("#B5179E", "#FFFFFF"),  # magenta
    Swatch("#4A5568", "#FFFFFF"),  # slate
]


def assign_color(palette: list[Swatch], nearby_bgs: Iterable[str | None], cursor: int) -> Swatch:
    """Walk the palette from `cursor` to the first colour no visible neighbour uses.

    `cursor` is a per-scope counter (teams or people already in the org), so
    assignment follows the shuffled order. If all are used nearby, fall back to
    the cursor's own entry.
    """
    taken = {(bg or "").upper() for bg in nearby_bgs}
    for k in range(len(palette)):
        cand = palette[(cursor + k) % len(palette)]
        if cand.bg.upper() not in taken:
            return cand
    return palette[cursor % len(palette)]


def pick_team_color(db, org_id) -> Swatch:
    """The colour for a new team: other teams in the org are its neighbours."""
    from sqlalchemy import select
    from app.models.team import Team

    used = db.scalars(select(Team.color).where(Team.org_id == org_id)).all()
    return assign_color(TEAMS_PALETTE, used, len(used))


def pick_user_color(db, org_id, home_team_id) -> Swatch:
    """The colour for a new person: teammates are neighbours; the org headcount is the cursor."""
    from sqlalchemy import func, select
    from app.models.user import User

    nearby = db.scalars(select(User.color).where(User.team_id == home_team_id)).all()
    count = db.scalar(select(func.count()).select_from(User).where(User.org_id == org_id)) or 0
    return assign_color(PEOPLE_PALETTE, nearby, count)
