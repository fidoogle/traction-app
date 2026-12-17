"""The Users page: user, teams they're on (crown = team admin), edit/delete."""

import re

from sqlalchemy import select

from app.db import SessionLocal
from app.models import TeamMembership


def _row(html: str, user_id) -> str:
    return re.search(rf'<tr id="user-row-{user_id}">.*?</tr>', html, re.S).group(0)


def test_users_table_has_user_member_of_and_actions_only(world, login):
    html = login("admin").get("/users").text
    head = re.search(r"<thead>.*?</thead>", html, re.S).group(0)
    assert len(re.findall(r"<th[ >]", head)) == 3
    assert "Member of" in head
    assert "Resend welcome" not in html
    assert 'name="password"' not in html


def test_member_of_shows_team_badges_and_all_teams_for_admins(world, login):
    html = login("admin").get("/users").text
    mia = _row(html, world["mia"])
    assert 'aria-label="Alpha"' in mia and 'aria-label="Bravo"' in mia
    assert "member-crown" not in mia
    assert "All teams" in _row(html, world["admin"])


def test_member_of_crowns_the_teams_a_user_administers(world, login):
    with SessionLocal() as db:
        m = db.scalar(
            select(TeamMembership).where(
                TeamMembership.user_id == world["mia"],
                TeamMembership.team_id == world["team_bravo"],
            )
        )
        m.is_team_admin = True
        db.commit()
    mia = _row(login("admin").get("/users").text, world["mia"])
    assert mia.count("member-crown") == 1
    assert 'aria-label="Bravo (team admin)"' in mia
    assert 'aria-label="Alpha"' in mia


def test_edit_drawer_holds_role_and_password(world, login):
    r = login("admin").get(f"/users/{world['mia']}/edit")
    assert r.status_code == 200
    assert f"/users/{world['mia']}/role" in r.text
    assert f"/users/{world['mia']}/password" in r.text


def test_edit_drawer_is_admin_only_and_org_scoped(world, login):
    assert login("mia").get(f"/users/{world['mia']}/edit").status_code == 403
    assert login("admin").get(f"/users/{world['other']}/edit").status_code == 404


def test_own_row_has_disabled_delete(world, login):
    html = login("admin").get("/users").text
    assert "icon-disabled-wrap" in _row(html, world["admin"])
    assert f'hx-delete="/users/{world["admin"]}"' not in html
    assert f'hx-delete="/users/{world["mia"]}"' in html


def test_edit_drawer_assigns_teams(world, login):
    c = login("admin")
    assert f"/users/{world['mia']}/teams" in c.get(f"/users/{world['mia']}/edit").text
    both = [str(world["team_alpha"]), str(world["team_bravo"])]
    r = c.put(f"/users/{world['mia']}/teams", data={"team_ids": both})
    assert r.status_code == 200
    with SessionLocal() as db:
        ids = {m.team_id for m in db.scalars(
            select(TeamMembership).where(TeamMembership.user_id == world["mia"]))}
    assert {str(i) for i in ids} == set(both)
    assert c.put(f"/users/{world['mia']}/teams", data={}).status_code == 422
    assert login("mia").put(
        f"/users/{world['mia']}/teams", data={"team_ids": both}
    ).status_code == 403
