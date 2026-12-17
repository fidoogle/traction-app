from app.core.team_colors import PALETTE, next_color


def test_next_color_is_unique_until_palette_exhausted():
    used = []
    for _ in PALETTE:
        used.append(next_color(used))
    assert sorted(used) == sorted(PALETTE)
    # Palette exhausted: reuse, but evenly.
    assert next_color(used) == PALETTE[0]


def test_next_color_ignores_missing_values():
    assert next_color([None, "#nope"]) == PALETTE[0]


def test_teams_page_shows_badges_not_names_in_cells(world, login):
    html = login("admin").get("/teams").text
    assert 'class="team-badge' in html
    assert 'aria-label="Alpha"' in html
