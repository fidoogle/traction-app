"""The Dashboard shows different things to a viewer, member, team admin and admin."""

from datetime import date, timedelta

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Measurable, Meeting, Scorecard, Seat, TeamMembership, Todo


def html_of(browser) -> str:
    return browser.get("/").text


def add_overdue_todo(world, owner: str, team: str, title: str, days_late: int = 3) -> None:
    with SessionLocal() as db:
        db.add(
            Todo(
                team_id=world[f"team_{team}"],
                owner_id=world[owner],
                title=title,
                due_date=date.today() - timedelta(days=days_late),
            )
        )
        db.commit()


def make_team_admin(world, user: str, team: str) -> None:
    with SessionLocal() as db:
        membership = db.scalar(
            select(TeamMembership).where(
                TeamMembership.user_id == world[user], TeamMembership.team_id == world[f"team_{team}"]
            )
        )
        membership.is_team_admin = True
        db.commit()


def test_viewer_sees_team_health_but_no_my_week(world, login):
    html = html_of(login("vic"))
    assert "Team health" in html
    assert "My week" not in html
    assert "needs your attention" not in html
    assert "Across the church" not in html


def test_member_my_week_lists_only_their_own_items_in_scope(world, login):
    add_overdue_todo(world, "mia", "alpha", "Mia late thing")
    add_overdue_todo(world, "max", "charlie", "Max late thing")
    mia = login("mia")
    html = html_of(mia)
    assert "My week" in html and "Mia late thing" in html
    assert "Max late thing" not in html
    # Mia's other team is not the current one, so it is not on the page.
    add_overdue_todo(world, "mia", "bravo", "Mia bravo thing")
    assert "Mia bravo thing" not in html_of(mia)
    mia.switch_team(world["team_bravo"])
    assert "Mia bravo thing" in html_of(mia)


def test_member_gets_no_management_or_church_wide_panels(world, login):
    add_overdue_todo(world, "mia", "alpha", "Mia late thing")
    html = html_of(login("mia"))
    assert "needs your attention" not in html
    assert "Across the church" not in html


def test_team_admin_sees_attention_only_for_the_team_they_administer(world, login):
    make_team_admin(world, "mia", "alpha")
    add_overdue_todo(world, "mia", "alpha", "Mia late thing")
    add_overdue_todo(world, "mia", "bravo", "Mia bravo thing")
    mia = login("mia")
    html = html_of(mia)
    assert "Alpha: needs your attention" in html
    assert "Mia Member" in html.split("needs your attention", 1)[1]  # per-person overdue count
    mia.switch_team(world["team_bravo"])
    assert "needs your attention" not in html_of(mia)  # not an admin of Bravo


def test_team_admin_attention_lists_vacant_seats_and_scorecard_gaps(world, login):
    make_team_admin(world, "mia", "alpha")
    with SessionLocal() as db:
        db.add(Seat(team_id=world["team_alpha"], title="Empty chair"))
        card = Scorecard(
            org_id=world["org"], team_id=world["team_alpha"], name="Running card",
            start_date=date.today() - timedelta(days=21),
        )
        db.add(card)
        db.flush()
        db.add(
            Measurable(scorecard_id=card.id, owner_id=None, name="Never entered", unit="number",
                       goal_value=1, goal_direction="gte", position=1)
        )
        db.commit()
    html = html_of(login("mia"))
    assert "Empty chair" in html
    assert "Never entered" in html and "no owner" in html


def test_admin_under_all_teams_gets_the_church_wide_roll_up(world, login):
    add_overdue_todo(world, "mia", "alpha", "Mia late thing")
    add_overdue_todo(world, "max", "charlie", "Max late thing")
    with SessionLocal() as db:
        for meeting in db.scalars(select(Meeting).where(Meeting.team_id == world["team_charlie"])):
            db.delete(meeting)
        db.commit()
    admin = login("admin")
    html = html_of(admin)
    assert "Across the church" in html
    assert "Mia Member" in html and "Max Member" in html
    assert "Teams with no meeting scheduled" in html
    assert "Olly Other" not in html  # never the other organization
    # ...and below it, one section for every team in the org (and none from another org).
    by_team = html.split("By team", 1)[1]
    for name in ("Alpha", "Bravo", "Charlie"):
        assert '<details class="team-seg"' in by_team and f'data-name="{name}"' in by_team
    assert 'data-name="Xray"' not in html
    assert "needs your attention" not in html  # the per-team heading is for the one-team view


def test_admin_on_one_team_gets_that_teams_attention_panel(world, login):
    add_overdue_todo(world, "mia", "alpha", "Mia late thing")
    admin = login("admin")
    admin.switch_team(world["team_alpha"])
    html = html_of(admin)
    assert "Alpha: needs your attention" in html
    assert "Across the church" not in html


def test_people_analyzer_never_reaches_the_dashboard(world, login):
    for who in ("admin", "mia", "vic"):
        assert "gets_it" not in html_of(login(who)).lower()


def test_the_admin_sections_are_open_only_where_something_needs_attention(world, login):
    add_overdue_todo(world, "max", "charlie", "Max late thing")
    html = html_of(login("admin")).split("By team", 1)[1]
    sections = html.split('<details class="team-seg"')[1:]
    opened = {name for sec in sections for name in ("Alpha", "Bravo", "Charlie")
              if sec.startswith(" open") and f'data-name="{name}"' in sec.split("</summary>")[0]}
    assert "Charlie" in opened  # has overdue work
