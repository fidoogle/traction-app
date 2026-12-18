"""Milestones inside a Rock: the 10-per-rock limit, who may edit / tick them,
and how ticking them moves the rock's status.

World: mia owns the Alpha and Bravo rocks, max owns Charlie's, vic is a viewer
on Alpha, admin is an org admin.
"""

from sqlalchemy import select

from app.db import SessionLocal
from app.models import ActivityLog, Rock, RockMilestone, RockStatus


def _form(world, team="alpha", owner="mia", **extra):
    return {
        "team_id": str(world[f"team_{team}"]),
        "owner_id": str(world[owner]),
        "title": "Launch the thing",
        "quarter": "2026-Q4",
        **extra,
    }


def _milestones(rock_id):
    with SessionLocal() as db:
        rows = db.scalars(
            select(RockMilestone).where(RockMilestone.rock_id == rock_id).order_by(RockMilestone.position)
        ).all()
        return [(str(m.id), m.title, m.is_done) for m in rows]


def _status(rock_id) -> RockStatus:
    with SessionLocal() as db:
        return db.get(Rock, rock_id).status


def _new_rock(world, admin, titles):
    resp = admin.post(
        "/rocks",
        data=_form(world, milestone_id=[""] * len(titles), milestone_title=titles),
    )
    assert resp.status_code == 200, resp.text
    with SessionLocal() as db:
        return db.scalars(select(Rock).where(Rock.title == "Launch the thing")).one().id


def test_create_rock_with_milestones(world, login):
    rock_id = _new_rock(world, login("admin"), ["Plan", "Build", "", "Ship"])
    assert [t for _, t, _ in _milestones(rock_id)] == ["Plan", "Build", "Ship"]  # blank dropped


def test_create_rock_without_milestones_is_unchanged(world, login):
    assert login("admin").post("/rocks", data=_form(world)).status_code == 200


def test_ten_milestones_allowed_eleven_refused(world, login):
    admin = login("admin")
    ten = [f"m{i}" for i in range(10)]
    assert admin.post("/rocks", data=_form(world, milestone_id=[""] * 10, milestone_title=ten)).status_code == 200
    eleven = ten + ["one too many"]
    resp = admin.post("/rocks", data=_form(world, milestone_id=[""] * 11, milestone_title=eleven))
    assert resp.status_code == 422
    # ...and editing an existing rock can't go past it either.
    rock = world["rock_alpha"]
    resp = admin.put(
        f"/rocks/{rock}",
        data=_form(world, status="on_track", milestone_id=[""] * 11, milestone_title=eleven),
    )
    assert resp.status_code == 422
    assert _milestones(rock) == []


def test_edit_adds_renames_and_deletes_milestones(world, login):
    admin = login("admin")
    rock_id = _new_rock(world, admin, ["Plan", "Build", "Ship"])
    (a, _, _), (b, _, _), (c, _, _) = _milestones(rock_id)
    resp = admin.put(
        f"/rocks/{rock_id}",
        data=_form(
            world,
            status="on_track",
            milestone_id=[b, a, ""],  # reordered, c dropped, one new
            milestone_title=["Build it", "Plan", "Celebrate"],
        ),
    )
    assert resp.status_code == 200, resp.text
    now = _milestones(rock_id)
    assert [t for _, t, _ in now] == ["Build it", "Plan", "Celebrate"]
    assert {i for i, _, _ in now} >= {a, b} and c not in {i for i, _, _ in now}


def test_edit_rejects_a_milestone_id_from_another_rock(world, login):
    admin = login("admin")
    rock_id = _new_rock(world, admin, ["Plan"])
    resp = admin.post(
        "/rocks", data=_form(world, team="bravo", title="Other", milestone_id=[""], milestone_title=["Theirs"])
    )
    assert resp.status_code == 200
    with SessionLocal() as db:
        other_id = str(db.scalar(select(RockMilestone.id).where(RockMilestone.title == "Theirs")))
    resp = admin.put(
        f"/rocks/{rock_id}",
        data=_form(world, status="on_track", milestone_id=[other_id], milestone_title=["Stolen"]),
    )
    assert resp.status_code == 422


def test_edit_keeps_done_state(world, login):
    admin = login("admin")
    rock_id = _new_rock(world, admin, ["Plan", "Build"])
    (a, _, _), (b, _, _) = _milestones(rock_id)
    assert admin.patch(f"/rocks/{rock_id}/milestones/{a}", data={"done": "true"}).status_code == 200
    admin.put(
        f"/rocks/{rock_id}",
        data=_form(world, status="on_track", milestone_id=[a, b], milestone_title=["Plan v2", "Build"]),
    )
    assert _milestones(rock_id)[0][1:] == ("Plan v2", True)


def test_owner_can_tick_but_not_edit(world, login):
    rock = world["rock_alpha"]  # owned by mia
    admin = login("admin")
    admin.put(
        f"/rocks/{rock}",
        data=_form(world, status="on_track", milestone_id=["", ""], milestone_title=["One", "Two"]),
    )
    one, two = (m[0] for m in _milestones(rock))
    mia = login("mia")
    assert mia.patch(f"/rocks/{rock}/milestones/{one}", data={"done": "true"}).status_code == 200
    assert _milestones(rock)[0][2] is True
    assert mia.patch(f"/rocks/{rock}/milestones/{one}", data={}).status_code == 200  # unticked
    assert _milestones(rock)[0][2] is False
    # Not the Rock's editor, though.
    resp = mia.put(
        f"/rocks/{rock}",
        data=_form(world, status="on_track", milestone_id=[one], milestone_title=["Hacked"]),
    )
    assert resp.status_code == 403


def test_other_people_cannot_tick(world, login):
    rock = world["rock_alpha"]
    login("admin").put(
        f"/rocks/{rock}",
        data=_form(world, status="on_track", milestone_id=[""], milestone_title=["One"]),
    )
    one = _milestones(rock)[0][0]
    assert login("vic").patch(f"/rocks/{rock}/milestones/{one}", data={"done": "true"}).status_code == 403
    # Max isn't on Alpha at all: the rock doesn't exist for him.
    assert login("max").patch(f"/rocks/{rock}/milestones/{one}", data={"done": "true"}).status_code == 404
    assert login("other").patch(f"/rocks/{rock}/milestones/{one}", data={"done": "true"}).status_code == 404
    assert _milestones(rock)[0][2] is False


def test_checkboxes_are_disabled_for_people_who_cannot_tick(world, login):
    rock = world["rock_alpha"]
    login("admin").put(
        f"/rocks/{rock}",
        data=_form(world, status="on_track", milestone_id=[""], milestone_title=["One"]),
    )
    assert "disabled" not in _checkbox_html(login("mia").get(f"/rocks/{rock}").text)
    assert "disabled" in _checkbox_html(login("vic").get(f"/rocks/{rock}").text)


def _checkbox_html(html: str) -> str:
    start = html.index('type="checkbox"')
    return html[start : html.index(">", html.index("<span>", start))]


def test_status_follows_the_milestones(world, login):
    rock = world["rock_alpha"]
    admin = login("admin")
    admin.put(
        f"/rocks/{rock}",
        data=_form(world, status="on_track", milestone_id=["", ""], milestone_title=["One", "Two"]),
    )
    one, two = (m[0] for m in _milestones(rock))
    mia = login("mia")

    mia.patch(f"/rocks/{rock}/milestones/{one}", data={"done": "true"})
    assert _status(rock) == RockStatus.ON_TRACK  # one still open
    mia.patch(f"/rocks/{rock}/milestones/{two}", data={"done": "true"})
    assert _status(rock) == RockStatus.DONE  # all done
    mia.patch(f"/rocks/{rock}/milestones/{one}", data={})
    assert _status(rock) == RockStatus.ON_TRACK  # reopened


def test_status_stays_manual_for_off_track_and_for_rocks_without_milestones(world, login):
    rock = world["rock_alpha"]
    admin = login("admin")
    assert admin.patch(f"/rocks/{rock}/status", data={"status": "done"}).status_code == 200
    assert _status(rock) == RockStatus.DONE  # no milestones: nothing reopens it
    admin.put(
        f"/rocks/{rock}",
        data=_form(world, status="off_track", milestone_id=[""], milestone_title=["One"]),
    )
    assert _status(rock) == RockStatus.OFF_TRACK  # the admin's choice wins


def test_editing_the_list_moves_the_status(world, login):
    admin = login("admin")
    rock_id = _new_rock(world, admin, ["One"])
    one = _milestones(rock_id)[0][0]
    admin.patch(f"/rocks/{rock_id}/milestones/{one}", data={"done": "true"})
    assert _status(rock_id) == RockStatus.DONE
    admin.put(  # a new, open milestone reopens the rock
        f"/rocks/{rock_id}",
        data=_form(world, status="done", milestone_id=[one, ""], milestone_title=["One", "Two"]),
    )
    assert _status(rock_id) == RockStatus.ON_TRACK


def test_deleting_a_rock_deletes_its_milestones(world, login):
    admin = login("admin")
    rock_id = _new_rock(world, admin, ["One", "Two"])
    assert admin.delete(f"/rocks/{rock_id}").status_code == 200
    assert _milestones(rock_id) == []


def test_list_shows_the_count(world, login):
    admin = login("admin")
    rock_id = _new_rock(world, admin, ["One", "Two", "Three"])
    one = _milestones(rock_id)[0][0]
    admin.patch(f"/rocks/{rock_id}/milestones/{one}", data={"done": "true"})
    html = admin.get("/rocks").text
    assert "1 / 3 milestones" in html


def test_milestone_changes_are_in_the_activity_log(world, login):
    admin = login("admin")
    rock_id = _new_rock(world, admin, ["One"])
    one = _milestones(rock_id)[0][0]
    admin.patch(f"/rocks/{rock_id}/milestones/{one}", data={"done": "true"})
    with SessionLocal() as db:
        entries = db.scalars(
            select(ActivityLog).where(ActivityLog.entity_type == "rock_milestone")
        ).all()
        assert [e.changes for e in entries if e.action == "updated"] == [["Marked done"]]
        assert entries[0].team_id == world["team_alpha"]
        # Creating a rock with milestones is one "created" entry for the rock, not one per milestone.
        assert not [e for e in entries if e.action == "created"]
    admin.delete(f"/rocks/{rock_id}")
    with SessionLocal() as db:
        assert not db.scalars(
            select(ActivityLog).where(ActivityLog.entity_type == "rock_milestone", ActivityLog.action == "deleted")
        ).all()


def test_milestone_notes_admin_edits_others_read(world, login):
    admin = login("admin")
    rock_id = _new_rock(world, admin, ["One"])
    one = _milestones(rock_id)[0][0]
    url = f"/rocks/{rock_id}/milestones/{one}/notes"
    resp = admin.put(url, data={"notes": "  Waiting on the board vote  "})
    assert resp.status_code == 200
    assert 'has-notes' in resp.text and f'data-notes-url="{url}"' in resp.text
    assert "<details" in resp.text and " open" in resp.text.split("<details", 1)[1].split(">", 1)[0]
    assert "Waiting on the board vote" in admin.get(url).text
    assert "<textarea" in admin.get(url).text
    # The rock's owner is not an editor: read-only, and can't write.
    mia = login("mia")
    got = mia.get(url)
    assert "Waiting on the board vote" in got.text and "<textarea" not in got.text
    assert mia.put(url, data={"notes": "x"}).status_code == 403
    # Clearing the notes stores NULL; a foreign milestone id is a 404.
    admin.put(url, data={"notes": " "})
    with SessionLocal() as db:
        assert db.get(RockMilestone, __import__("uuid").UUID(one)).notes is None
    assert admin.get(f"/rocks/{rock_id}/milestones/{__import__('uuid').uuid4()}/notes").status_code == 404


def _dues(rock_id):
    with SessionLocal() as db:
        rows = db.scalars(
            select(RockMilestone).where(RockMilestone.rock_id == rock_id).order_by(RockMilestone.position)
        ).all()
        return [m.due_date.isoformat() if m.due_date else None for m in rows]


def test_milestone_due_dates_are_optional_and_editable(world, login):
    admin = login("admin")
    resp = admin.post(
        "/rocks",
        data=_form(
            world,
            milestone_id=["", ""],
            milestone_title=["One", "Two"],
            milestone_due=["2030-01-05", ""],
        ),
    )
    assert resp.status_code == 200, resp.text
    with SessionLocal() as db:
        rock_id = db.scalars(select(Rock).where(Rock.title == "Launch the thing")).one().id
    assert _dues(rock_id) == ["2030-01-05", None]
    one, two = (m[0] for m in _milestones(rock_id))
    admin.patch(f"/rocks/{rock_id}/milestones/{one}", data={"done": "true"})

    # Change one date, clear the other; done state and ids survive.
    resp = admin.put(
        f"/rocks/{rock_id}",
        data=_form(world, milestone_id=[one, two], milestone_title=["One", "Two"], milestone_due=["", "2030-02-01"], status="on_track"),
    )
    assert resp.status_code == 200, resp.text
    assert _dues(rock_id) == [None, "2030-02-01"]
    assert [m[2] for m in _milestones(rock_id)] == [True, False]


def test_bad_milestone_due_date_is_refused(world, login):
    admin = login("admin")
    resp = admin.post(
        "/rocks",
        data=_form(world, milestone_id=[""], milestone_title=["One"], milestone_due=["soon"]),
    )
    assert resp.status_code == 422
    resp = admin.post(
        "/rocks",
        data=_form(world, milestone_id=["", ""], milestone_title=["One", "Two"], milestone_due=["2030-01-01"]),
    )
    assert resp.status_code == 422


def test_overdue_open_milestones_are_flagged(world, login):
    admin = login("admin")
    resp = admin.post(
        "/rocks",
        data=_form(
            world,
            milestone_id=["", "", ""],
            milestone_title=["Late", "Ticked", "Later"],
            milestone_due=["2000-01-01", "2000-01-01", "2999-01-01"],
        ),
    )
    assert resp.status_code == 200, resp.text
    with SessionLocal() as db:
        rock_id = db.scalars(select(Rock).where(Rock.title == "Launch the thing")).one().id
    ticked = _milestones(rock_id)[1][0]
    admin.patch(f"/rocks/{rock_id}/milestones/{ticked}", data={"done": "true"})
    html = admin.get("/rocks").text
    assert html.count("overdue, was due") == 1
    assert "1 overdue" in html
    assert "due Jan 1" in html and "due Jan 1" in html


def test_milestone_due_date_change_is_logged(world, login):
    admin = login("admin")
    rock_id = _new_rock(world, admin, ["One"])
    one = _milestones(rock_id)[0][0]
    admin.put(
        f"/rocks/{rock_id}",
        data=_form(world, milestone_id=[one], milestone_title=["One"], milestone_due=["2030-03-03"], status="on_track"),
    )
    with SessionLocal() as db:
        entries = db.scalars(
            select(ActivityLog).where(ActivityLog.entity_type == "rock_milestone", ActivityLog.action == "updated")
        ).all()
        assert entries and entries[0].changes == ["Due date: none → Mar 3, 2030"]
