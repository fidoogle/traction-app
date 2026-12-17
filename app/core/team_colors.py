"""Badge colours for teams.

Each team gets its own colour, stored on the team so it stays put when other
teams are added or removed. White initials stay legible on all of them.
"""
from collections import Counter
from typing import Iterable

PALETTE = [
    "#1a4fb5", "#c62828", "#2e7d32", "#8e24aa", "#d84315", "#00838f",
    "#b26a00", "#ad1457", "#4527a0", "#558b2f", "#0277bd", "#6d4c41",
    "#00796b", "#e64a19", "#546e7a", "#7a8b00",
]


def next_color(used: Iterable[str | None]) -> str:
    """The first palette colour no team has; once all are taken, the least used."""
    counts = Counter(c for c in used if c in PALETTE)
    return min(PALETTE, key=lambda c: (counts[c], PALETTE.index(c)))
