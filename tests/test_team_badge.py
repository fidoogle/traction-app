from app.core.team_colors import PEOPLE_PALETTE, TEAMS_PALETTE, assign_color


def test_assign_color_skips_colors_used_nearby():
    first = assign_color(TEAMS_PALETTE, [], 0)
    assert first == TEAMS_PALETTE[0]
    assert assign_color(TEAMS_PALETTE, [first.bg], 0) == TEAMS_PALETTE[1]


def test_assign_color_walks_from_cursor_and_wraps():
    assert assign_color(PEOPLE_PALETTE, [], 23) == PEOPLE_PALETTE[3]


def test_assign_color_unique_until_palette_exhausted_then_falls_back():
    used = []
    for _ in TEAMS_PALETTE:
        used.append(assign_color(TEAMS_PALETTE, used, len(used)).bg)
    assert len(set(used)) == len(TEAMS_PALETTE)
    assert assign_color(TEAMS_PALETTE, used, 20) == TEAMS_PALETTE[0]


def test_palettes_are_20_entries_with_text_pairs():
    for pal in (TEAMS_PALETTE, PEOPLE_PALETTE):
        assert len(pal) == 20 and len({s.bg for s in pal}) == 20
        assert all(s.text in ("#FFFFFF", "#1A1A1A") for s in pal)


def test_teams_page_shows_badges_not_names_in_cells(world, login):
    html = login("admin").get("/teams").text
    assert 'class="team-badge' in html
    assert 'aria-label="Alpha"' in html


def test_new_team_stores_its_color_pair(world, login):
    from app.db import SessionLocal
    from app.models import Team

    client = login("admin")
    client.post("/teams", data={"name": "Delta"})
    with SessionLocal() as db:
        team = db.query(Team).filter_by(name="Delta").one()
        assert (team.color, team.color_text) in {(s.bg, s.text) for s in TEAMS_PALETTE}
