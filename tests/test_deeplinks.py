"""Links into the app: ?focus=, ?team= and list filters (app/core/links.py,
app/web/deeplinks.py). The point of every test here: a link can narrow or
highlight what you can already see, and never widens it."""

import uuid
from datetime import date, datetime, timezone

import pytest

from app.core.links import entity_url, is_safe_internal_url, list_url, scorecard_url
from conftest import titles

ID = "11111111-2222-3333-4444-555555555555"


# --- The link builders and the allow-list ---------------------------------


def test_list_url_builds_filters_and_skips_empty_ones():
    assert list_url("rocks") == "/rocks"
    assert list_url("rocks", status="off_track", quarter="2026-Q4", owner=None, team="") == (
        "/rocks?status=off_track&quarter=2026-Q4"
    )
    assert list_url("todos", overdue=1, team="all") == "/todos?overdue=1&team=all"
    assert list_url("meetings", **{"from": "2026-10-01", "to": "2026-10-31"}) == (
        "/meetings?from=2026-10-01&to=2026-10-31"
    )


def test_list_url_escapes_values():
    assert list_url("issues", q="a&b=c d") == "/issues?q=a%26b%3Dc+d"


def test_list_url_rejects_unknown_views_and_filters():
    with pytest.raises(ValueError):
        list_url("nope")
    with pytest.raises(ValueError):
        list_url("rocks", color="red")
    with pytest.raises(ValueError):
        list_url("vto", status="x")


def test_entity_and_scorecard_urls():
    assert entity_url("rock", ID) == f"/rocks?focus={ID}"
    assert entity_url("seat", uuid.UUID(ID)) == f"/seats?focus={ID}"
    with pytest.raises(ValueError):
        entity_url("pizza", ID)
    assert scorecard_url(ID) == f"/scorecards/{ID}"
    assert scorecard_url(ID, "m1", 3) == f"/scorecards/{ID}?measurable=m1&week=3"
    # A week with no measurable means nothing.
    assert scorecard_url(ID, None, 3) == f"/scorecards/{ID}"


@pytest.mark.parametrize(
    "url",
    [
        "/",
        "/rocks",
        "/rocks?status=off_track&team=all",
        f"/rocks?focus={ID}",
        "/vto?team=" + ID,
        "/scorecards",
        f"/scorecards/{ID}?measurable={ID}&week=2",
        "/users?focus=" + ID,
    ],
)
def test_safe_internal_urls(url):
    assert is_safe_internal_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "rocks",
        "//evil.example/rocks",
        "https://evil.example/rocks",
        "http://localhost:8000/rocks",
        "javascript:alert(1)",
        "/\\evil.example",
        "/rocks#frag",
        "/logout",
        "/login",
        "/settings",
        "/api/users",
        "/static/style.css",
        "/scorecards/not-a-uuid",
        f"/scorecards/{ID}/measurables",
        "/rocks/../logout",
        "/rocks\n",
        "/rocks%0d",
    ],
)
def test_unsafe_internal_urls(url):
    assert not is_safe_internal_url(url)


# --- ?focus= -----------------------------------------------------------------

LISTS = {
    "/rocks": ("rock", 'id="rocks-table-body"', "rock"),
    "/issues": ("issue", 'id="issues-table-body"', "issue"),
    "/todos": ("todo", 'id="todos-table-body"', "todo"),
    "/seats": ("seat", 'id="seat-tree-container"', "seat"),
}


def shown(browser, url, kind, marker) -> set[str]:
    resp = browser.get(url)
    assert resp.status_code == 200, resp.text
    assert marker in resp.text
    return titles(resp.text.split(marker, 1)[1], kind)


@pytest.mark.parametrize("path", LISTS)
def test_focus_on_another_of_your_teams_switches_to_it(world, login, path):
    kind, marker, key = LISTS[path]
    mia = login("mia")  # on Alpha and Bravo, working in Alpha
    assert shown(mia, path, kind, marker) == {"alpha"}
    target = world[f"{key}_bravo"]
    assert shown(mia, f"{path}?focus={target}", kind, marker) == {"bravo"}
    # The switch sticks, like opening another team's scorecard does.
    assert mia.client.cookies.get("current_team") == str(world["team_bravo"])
    assert shown(mia, path, kind, marker) == {"bravo"}


@pytest.mark.parametrize("path", LISTS)
def test_focus_on_a_team_you_are_not_on_changes_nothing(world, login, path):
    kind, marker, key = LISTS[path]
    mia = login("mia")
    before = mia.get(path)
    after = mia.get(f"{path}?focus={world[f'{key}_charlie']}")
    assert after.status_code == 200
    assert shown(mia, f"{path}?focus={world[f'{key}_charlie']}", kind, marker) == {"alpha"}
    assert "current_team" not in after.headers.get("set-cookie", "")
    assert titles(before.text, kind) == titles(after.text, kind)


@pytest.mark.parametrize("path", LISTS)
def test_focus_on_another_organizations_item_changes_nothing(world, login, path):
    kind, marker, key = LISTS[path]
    mia = login("mia")
    assert shown(mia, f"{path}?focus={world[f'{key}_xray']}", kind, marker) == {"alpha"}


@pytest.mark.parametrize("junk", ["", "nope", "../etc", str(uuid.uuid4()), "1' OR '1'='1"])
def test_junk_focus_is_ignored(world, login, junk):
    resp = login("mia").get("/rocks", params={"focus": junk})
    assert resp.status_code == 200
    assert titles(resp.text, "rock") == {"alpha"}


def test_admin_under_all_teams_stays_on_all_teams(world, login):
    admin = login("admin")
    resp = admin.get(f"/rocks?focus={world['rock_charlie']}")
    assert titles(resp.text.split('id="rocks-table-body"', 1)[1], "rock") == {
        "alpha", "bravo", "charlie",
    }
    assert "current_team" not in resp.headers.get("set-cookie", "")


def test_seats_have_an_element_to_highlight(world, login):
    html = login("mia").get("/seats").text
    assert f'id="seat-{world["seat_alpha"]}"' in html


def test_focus_script_is_served_and_loaded(world, login):
    mia = login("mia")
    assert mia.client.get("/static/focus.js").status_code == 200
    assert "/static/focus.js" in mia.get("/rocks").text


# --- ?team= ------------------------------------------------------------------


def test_team_all_shows_every_team_you_are_on_and_no_others(world, login):
    mia = login("mia")
    resp = mia.get("/rocks?team=all")
    assert titles(resp.text.split('id="rocks-table-body"', 1)[1], "rock") == {"alpha", "bravo"}
    assert "All of your teams" in resp.text
    # Only for that request: her current team is unchanged.
    assert shown(mia, "/rocks", "rock", 'id="rocks-table-body"') == {"alpha"}


def test_team_param_picks_one_of_your_teams_for_one_request(world, login):
    mia = login("mia")
    assert shown(mia, f"/rocks?team={world['team_bravo']}", "rock", 'id="rocks-table-body"') == {"bravo"}
    assert shown(mia, "/rocks", "rock", 'id="rocks-table-body"') == {"alpha"}


@pytest.mark.parametrize("other", ["team_charlie", "team_xray"])
def test_team_param_for_a_team_you_cannot_reach_is_ignored(world, login, other):
    mia = login("mia")
    resp = mia.get(f"/rocks?team={world[other]}")
    assert titles(resp.text.split('id="rocks-table-body"', 1)[1], "rock") == {"alpha"}
    assert "Filtered" not in resp.text


def test_team_all_cannot_widen_a_viewers_view(world, login):
    resp = login("vic").get("/rocks?team=all")
    assert titles(resp.text.split('id="rocks-table-body"', 1)[1], "rock") == {"alpha"}


def test_scorecards_accept_team_all(world, login):
    resp = login("mia").get("/scorecards?team=all")
    assert titles(resp.text.split('id="scorecards-table-body"', 1)[1], "card") == {"alpha", "bravo"}


def test_vto_team_param_switches_to_a_team_you_are_on(world, login):
    mia = login("mia")
    assert titles(mia.get("/vto").text, "purpose") == {"alpha"}
    resp = mia.get(f"/vto?team={world['team_bravo']}")
    assert titles(resp.text, "purpose") == {"bravo"}
    assert mia.client.cookies.get("current_team") == str(world["team_bravo"])


def test_vto_team_param_for_another_team_changes_nothing(world, login):
    mia = login("mia")
    resp = mia.get(f"/vto?team={world['team_charlie']}")
    assert titles(resp.text, "purpose") == {"alpha"}


def test_admin_can_open_one_teams_vto_from_all_teams(world, login):
    admin = login("admin")
    resp = admin.get(f"/vto?team={world['team_charlie']}")
    assert titles(resp.text, "purpose") == {"charlie"}
    # Another organization's team is not reachable, and shows the picker.
    assert titles(login("admin").get(f"/vto?team={world['team_xray']}").text, "purpose") == set()


def test_seats_team_param(world, login):
    mia = login("mia")
    assert shown(mia, f"/seats?team={world['team_bravo']}", "seat", 'id="seat-tree-container"') == {"bravo"}
    assert shown(mia, f"/seats?team={world['team_charlie']}", "seat", 'id="seat-tree-container"') == {"bravo"}


# --- Filters -----------------------------------------------------------------


def rows(browser, url, kind, marker):
    return shown(browser, url, kind, marker)


def test_rock_filters(world, login):
    admin = login("admin")
    body = 'id="rocks-table-body"'
    assert rows(admin, "/rocks?status=on_track", "rock", body) == {"alpha", "bravo", "charlie"}
    assert rows(admin, "/rocks?status=off_track", "rock", body) == set()
    assert rows(admin, "/rocks?quarter=2026-Q4", "rock", body) == {"alpha", "bravo", "charlie"}
    assert rows(admin, "/rocks?quarter=2027-Q1", "rock", body) == set()
    assert rows(admin, f"/rocks?owner={world['max']}", "rock", body) == {"charlie"}
    assert rows(admin, f"/rocks?owner={world['mia']}&status=on_track", "rock", body) == {"alpha", "bravo"}


def test_filters_show_a_banner_with_a_way_out(world, login):
    html = login("admin").get("/rocks?status=off_track").text
    assert "Filtered" in html
    assert "Status: off track" in html
    assert 'href="/rocks"' in html
    assert "No rocks match these filters." in html
    plain = login("admin").get("/rocks").text
    assert "Filtered" not in plain


def test_junk_filters_are_ignored_not_errors(world, login):
    admin = login("admin")
    for query in ("status=banana", "owner=not-a-uuid", "quarter=", "owner=" + str(uuid.uuid4())):
        resp = admin.get(f"/rocks?{query}")
        assert resp.status_code == 200, query
        assert titles(resp.text.split('id="rocks-table-body"', 1)[1], "rock") == {
            "alpha", "bravo", "charlie",
        }, query
        assert "Filtered" not in resp.text, query


def test_owner_filter_ignores_people_in_other_organizations(world, login):
    resp = login("admin").get(f"/rocks?owner={world['other']}")
    assert "Filtered" not in resp.text
    assert "Olly Other" not in resp.text


def test_filters_never_widen_what_a_member_sees(world, login):
    mia = login("mia")
    body = 'id="rocks-table-body"'
    # Max owns Charlie's rock; Mia is not on Charlie.
    assert rows(mia, f"/rocks?owner={world['max']}", "rock", body) == set()
    assert rows(mia, "/rocks?status=on_track&team=all", "rock", body) == {"alpha", "bravo"}


def test_issue_filters(world, login):
    admin = login("admin")
    body = 'id="issues-table-body"'
    assert rows(admin, "/issues?status=open", "issue", body) == {"alpha", "bravo", "charlie"}
    assert rows(admin, "/issues?status=resolved", "issue", body) == set()
    assert rows(admin, "/issues?q=BRAVO", "issue", body) == {"bravo"}
    # LIKE wildcards in the search are plain characters.
    assert rows(admin, "/issues?q=%25", "issue", body) == set()
    assert rows(admin, "/issues?q=_", "issue", body) == set()


def test_todo_filters_including_overdue(world, login):
    from app.db import SessionLocal
    from app.models import Todo

    db = SessionLocal()
    try:
        db.add_all(
            [
                Todo(team_id=world["team_alpha"], owner_id=world["mia"], title="alpha late todo",
                     due_date=date(2020, 1, 1)),
                Todo(team_id=world["team_bravo"], owner_id=world["mia"], title="bravo future todo",
                     due_date=date(2099, 1, 1)),
            ]
        )
        db.commit()
    finally:
        db.close()

    admin = login("admin")
    body = 'id="todos-table-body"'
    resp = admin.get("/todos?overdue=1")
    assert "alpha late todo" in resp.text
    assert "bravo future todo" not in resp.text
    assert "Overdue" in resp.text
    assert "alpha late todo" in admin.get("/todos").text
    assert rows(admin, f"/todos?owner={world['max']}", "todo", body) == {"charlie"}
    assert rows(admin, "/todos?status=done", "todo", body) == set()


def test_meeting_filters(world, login):
    def listed(browser, url):
        body = browser.get(url).text.split('id="meetings-table-body"', 1)[1]
        return {n for n in ("Alpha", "Bravo", "Charlie") if f'data-name="{n}"' in body}

    admin = login("admin")
    assert listed(admin, "/meetings?from=2099-01-01&to=2099-01-01") == {"Alpha", "Bravo", "Charlie"}
    assert listed(admin, "/meetings?to=2098-12-31") == set()
    assert listed(admin, "/meetings?from=2099-01-02") == set()
    assert listed(admin, "/meetings?status=scheduled") == {"Alpha", "Bravo", "Charlie"}
    assert listed(admin, "/meetings?status=canceled") == set()
    assert listed(admin, "/meetings?from=garbage&to=also-garbage") == {"Alpha", "Bravo", "Charlie"}
    assert listed(login("mia"), "/meetings?team=all") == {"Alpha", "Bravo"}


def test_a_meeting_late_in_the_local_day_is_inside_that_day(world, login):
    """The day range is in the organization's time zone, not UTC."""
    from app.db import SessionLocal
    from app.models import Meeting

    db = SessionLocal()
    try:
        # 2030-06-15 23:30 US Central (UTC-5) is already the 16th in UTC.
        db.add(Meeting(team_id=world["team_alpha"],
                       scheduled_start=datetime(2030, 6, 16, 4, 30, tzinfo=timezone.utc),
                       location="late one"))
        db.commit()
    finally:
        db.close()
    admin = login("admin")
    assert "late one" in admin.get("/meetings?from=2030-06-15&to=2030-06-15").text
    assert "late one" not in admin.get("/meetings?from=2030-06-16&to=2030-06-16").text
