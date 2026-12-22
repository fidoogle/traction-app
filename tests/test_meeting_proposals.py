"""What the AI suggests doing about the lists after a meeting: what it is shown, what it can point
at, and that nothing changes until a team admin accepts."""

import json
from datetime import date

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import ActivityLog, Issue, IssueStatus, MeetingProposal, Rock, RockStatus, Todo, TodoStatus
from fixtures_chat import calls
# Fixtures and helpers shared with the recap tests.
from test_meeting_recap_ai import GOOD, admin, clock, generate, hold, model, summary_of  # noqa: F401


def recap_with(*proposals):
    return calls(("record_recap", {**GOOD, "proposals": list(proposals)}))


def made(world, admin, clock, model, *proposals):
    client = model(recap_with(*proposals))
    mid = hold(admin, clock)
    generate(admin, mid)
    return mid, client


def rows(mid):
    with SessionLocal() as db:
        found = db.scalars(select(MeetingProposal).where(MeetingProposal.meeting_id == mid)
                           .order_by(MeetingProposal.position)).all()
        db.expunge_all()
        return found


def accept(browser, mid, proposal, **form):
    return browser.post(f"/meetings/{mid}/proposals/{proposal.id}/accept", data=form)


def get(model_cls, record_id):
    with SessionLocal() as db:
        found = db.get(model_cls, record_id)
        db.expunge_all()
        return found


TODO = {"kind": "new_todo", "title": "Call the roofer", "owner": "Mia Member", "due": "2026-10-20",
        "reason": "Mia agreed to get a quote.", "step": 4}


# --- what the AI is shown ---------------------------------------------------------------------


def test_it_is_shown_this_teams_open_items_with_refs_and_nothing_else(world, admin, clock, model):
    _, client = made(world, admin, clock, model)
    sent = client.requests[0]["messages"][0]["content"]
    lists = json.loads(sent.split("data, for matching what was said to what is already there):\n")[1].split("\n\n")[0])
    assert lists["open_issues"] == [{"ref": "i1", "title": "alpha issue"}]
    assert lists["open_todos"] == [{"ref": "t1", "title": "alpha todo", "owner": "Mia Member", "due": None}]
    assert lists["open_rocks_this_quarter"][0]["ref"] == "k1" and lists["open_rocks_this_quarter"][0]["title"] == "alpha rock"
    assert set(lists["people"]) == {"Ada Admin", "Mia Member", "Vic Viewer"}
    for other_team in ("bravo", "charlie", "xray"):
        assert other_team not in sent
    assert "gets_it" not in sent and "Max Member" not in sent and "Olly" not in sent   # no other team, no People Analyzer


def test_item_notes_go_with_the_item_cut_short(world, admin, clock, model):
    with SessionLocal() as db:
        db.get(Issue, world["issue_alpha"]).notes = "Leaks after rain. " * 60
        db.commit()
    _, client = made(world, admin, clock, model)
    sent = client.requests[0]["messages"][0]["content"]
    assert "Leaks after rain." in sent and "..." in sent and sent.count("Leaks after rain.") < 30


# --- validating what comes back ---------------------------------------------------------------------


def test_only_well_formed_suggestions_about_things_it_was_shown_are_kept(world, admin, clock, model):
    good = [TODO,
            {"kind": "new_issue", "title": "Parking lot lights out", "reason": "Raised."},
            {"kind": "close_issue", "ref": "i1", "reason": "Fixed last week."},
            {"kind": "rock_status", "ref": "k1", "status": "off_track", "reason": "Behind."}]
    bad = [{"kind": "delete_everything", "ref": "i1", "reason": "x"},
           {"kind": "close_issue", "ref": "i99", "reason": "no such ref"},
           {"kind": "close_issue", "ref": "t1", "reason": "a to-do's ref on an issue"},
           {"kind": "close_todo", "ref": "../../etc", "reason": "x"},
           {"kind": "rock_status", "ref": "k1", "status": "on_track", "reason": "already on track"},
           {"kind": "rock_status", "ref": "k1", "status": "exploded", "reason": "x"},
           {"kind": "new_todo", "title": "Alpha  TODO", "reason": "repeats an open to-do"},
           {"kind": "new_issue", "title": "  ", "reason": "empty"},
           {"kind": "new_issue", "title": "Parking lot lights out", "reason": "a repeat"},
           "junk", None, {"kind": "new_todo", "title": "T" * 400, "reason": "long"}]
    mid, _ = made(world, admin, clock, model, *good, *bad)
    kept = rows(mid)
    assert [(p.kind, p.title or p.target_title) for p in kept] == [
        ("new_todo", "Call the roofer"), ("new_issue", "Parking lot lights out"),
        ("close_issue", "alpha issue"), ("rock_status", "alpha rock"), ("new_todo", "T" * 255),
    ]
    assert kept[0].owner_id == world["mia"] and kept[0].due_date == date(2026, 10, 20) and kept[0].step == 4
    assert kept[2].target_id == world["issue_alpha"] and kept[3].new_status == "off_track"
    assert all(p.status == "pending" for p in kept)


def test_an_owner_or_date_it_cannot_justify_is_left_blank(world, admin, clock, model):
    mid, _ = made(world, admin, clock, model,
                  {"kind": "new_todo", "title": "Order chairs", "owner": "Nobody Here", "due": "2001-01-01", "reason": "r"},
                  {"kind": "new_todo", "title": "Order tables", "owner": "Max Member", "due": "soon", "reason": "r"},
                  {"kind": "new_todo", "title": "Order tents", "owner": "mia", "reason": "r"})
    a, b, c = rows(mid)
    assert (a.owner_id, a.due_date) == (None, None)     # unknown person; a date before the meeting
    assert (b.owner_id, b.due_date) == (None, None)     # someone from another team
    assert c.owner_id == world["mia"]                    # a first name that only one person has


def test_nothing_changes_until_someone_accepts(world, admin, clock, model):
    mid, _ = made(world, admin, clock, model, TODO,
                  {"kind": "close_issue", "ref": "i1", "reason": "Fixed."})
    assert get(Issue, world["issue_alpha"]).status == IssueStatus.OPEN
    with SessionLocal() as db:
        assert [t.title for t in db.scalars(select(Todo).where(Todo.team_id == world["team_alpha"]))] == ["alpha todo"]


# --- who sees what ----------------------------------------------------------------------------------


def test_admins_see_cards_to_act_on_and_everyone_else_only_what_was_done(world, login, admin, clock, model):
    mid, _ = made(world, admin, clock, model, TODO, {"kind": "close_issue", "ref": "i1", "reason": "Fixed."})
    page = admin.get(f"/meetings/{mid}/recap").text
    assert "Suggested actions" in page and "Call the roofer" in page and "Mark solved" in page
    mia = login("mia").get(f"/meetings/{mid}/recap").text
    assert "Call the roofer" not in mia and "Suggested actions" not in mia
    first = rows(mid)[0]
    accept(admin, mid, first, title="Call the roofer", owner_id=str(world["mia"]))
    mia = login("mia").get(f"/meetings/{mid}/recap").text
    assert "Action items" in mia and "To-do added: Call the roofer" in mia and "Mark solved" not in mia


def test_only_admins_of_the_team_can_accept_or_dismiss(world, login, admin, clock, model):
    mid, _ = made(world, admin, clock, model, TODO)
    p = rows(mid)[0]
    for who, expected in (("mia", 403), ("vic", 403), ("max", 404)):
        browser = login(who)
        assert accept(browser, mid, p, title="x", owner_id=str(world["mia"])).status_code == expected
        assert browser.post(f"/meetings/{mid}/proposals/{p.id}/dismiss").status_code == expected
    assert rows(mid)[0].status == "pending"


# --- accepting ----------------------------------------------------------------------------------------


def test_accepting_a_todo_creates_it_for_the_chosen_owner_and_is_logged(world, admin, clock, model):
    mid, _ = made(world, admin, clock, model, TODO)
    p = rows(mid)[0]
    html = accept(admin, mid, p, title="Call the roofer today", owner_id=str(world["vic"]), due_date="2099-02-01").text
    assert "To-do added: Call the roofer today" in html
    with SessionLocal() as db:
        todo = db.scalar(select(Todo).where(Todo.title == "Call the roofer today"))
        assert (todo.team_id, todo.owner_id, todo.due_date) == (world["team_alpha"], world["vic"], date(2099, 2, 1))
        assert db.scalar(select(ActivityLog).where(ActivityLog.entity_id == todo.id)) is not None   # logged as a person's action
    done = rows(mid)[0]
    assert done.status == "accepted" and done.result_url.startswith("/todos?focus=") and done.decided_by_id == world["admin"]
    assert "already been dealt with" in accept(admin, mid, done, title="x", owner_id=str(world["mia"])).text


def test_a_todo_needs_a_title_and_an_owner_on_the_team(world, admin, clock, model):
    mid, _ = made(world, admin, clock, model, {"kind": "new_todo", "title": "Order chairs", "reason": "r"})
    p = rows(mid)[0]
    assert "Choose who" in accept(admin, mid, p, title="Order chairs", owner_id="").text
    assert "on this team" in accept(admin, mid, p, title="Order chairs", owner_id=str(world["max"])).text
    assert "title" in accept(admin, mid, p, title="  ", owner_id=str(world["mia"])).text
    assert "due date" in accept(admin, mid, p, title="x", owner_id=str(world["mia"]), due_date="nope").text
    assert rows(mid)[0].status == "pending"
    with SessionLocal() as db:
        assert db.scalar(select(Todo).where(Todo.title == "Order chairs")) is None


def test_accepting_an_issue_and_a_rock(world, admin, clock, model):
    mid, _ = made(world, admin, clock, model,
                  {"kind": "new_issue", "title": "Nursery needs a sitter", "reason": "r"},
                  {"kind": "new_rock", "title": "Launch the new website", "owner": "Mia Member", "reason": "r"})
    issue_p, rock_p = rows(mid)
    assert "Choose who" in accept(admin, mid, rock_p, title="x", owner_id="", quarter="2026-Q4").text
    assert "quarter" in accept(admin, mid, rock_p, title="x", owner_id=str(world["mia"]), quarter=" ").text
    accept(admin, mid, issue_p, title="Nursery needs a sitter")
    accept(admin, mid, rock_p, title="Launch the new website", owner_id=str(world["mia"]), quarter="2026-Q4")
    with SessionLocal() as db:
        issue = db.scalar(select(Issue).where(Issue.title == "Nursery needs a sitter"))
        rock = db.scalar(select(Rock).where(Rock.title == "Launch the new website"))
        assert issue.team_id == world["team_alpha"] and issue.status == IssueStatus.OPEN
        assert (rock.team_id, rock.owner_id, rock.quarter, rock.status) == (
            world["team_alpha"], world["mia"], "2026-Q4", RockStatus.ON_TRACK)


def test_accepting_closures_and_a_rock_status_change(world, admin, clock, model):
    mid, _ = made(world, admin, clock, model,
                  {"kind": "close_issue", "ref": "i1", "reason": "Fixed."},
                  {"kind": "close_todo", "ref": "t1", "reason": "Done."},
                  {"kind": "rock_status", "ref": "k1", "status": "done", "reason": "Finished."})
    for p in rows(mid):
        accept(admin, mid, p)
    assert get(Issue, world["issue_alpha"]).status == IssueStatus.RESOLVED
    assert get(Todo, world["todo_alpha"]).status == TodoStatus.DONE
    assert get(Rock, world["rock_alpha"]).status == RockStatus.DONE
    assert all(p.status == "accepted" and p.result_url for p in rows(mid))
    # Other teams' records are untouched.
    assert get(Issue, world["issue_bravo"]).status == IssueStatus.OPEN


def test_a_record_that_changed_since_is_not_touched_and_the_suggestion_is_dismissed(world, admin, clock, model):
    mid, _ = made(world, admin, clock, model, {"kind": "close_issue", "ref": "i1", "reason": "Fixed."})
    with SessionLocal() as db:
        db.get(Issue, world["issue_alpha"]).status = IssueStatus.DROPPED
        db.commit()
    html = accept(admin, mid, rows(mid)[0]).text
    assert "has changed since" in html
    assert get(Issue, world["issue_alpha"]).status == IssueStatus.DROPPED
    assert rows(mid)[0].status == "dismissed"


def test_a_suggestion_cannot_be_pointed_at_another_teams_record(world, admin, clock, model):
    mid, _ = made(world, admin, clock, model, {"kind": "close_issue", "ref": "i1", "reason": "Fixed."})
    with SessionLocal() as db:                       # as if the row were tampered with
        db.get(MeetingProposal, rows(mid)[0].id).target_id = world["issue_bravo"]
        db.commit()
    accept(admin, mid, rows(mid)[0])
    assert get(Issue, world["issue_bravo"]).status == IssueStatus.OPEN
    assert rows(mid)[0].status == "dismissed"


def test_dismissing(world, admin, clock, model):
    mid, _ = made(world, admin, clock, model, TODO, {"kind": "close_issue", "ref": "i1", "reason": "Fixed."})
    first, second = rows(mid)
    html = admin.post(f"/meetings/{mid}/proposals/{first.id}/dismiss").text
    assert "Call the roofer" not in html and "1 suggestion dismissed" in html
    assert get(Issue, world["issue_alpha"]).status == IssueStatus.OPEN
    assert "already been dealt with" in accept(admin, mid, first, title="x", owner_id=str(world["mia"])).text


# --- making and replacing the recap -----------------------------------------------------------------


def test_generating_also_refreshes_the_suggestions_card(world, admin, clock, model):
    client = model(recap_with(TODO))
    mid = hold(admin, clock)
    html = generate(admin, mid).text
    assert 'id="meeting-proposals" hx-swap-oob="true"' in html and "Call the roofer" in html
    assert 'id="meeting-proposals" hx-swap-oob' not in admin.get(f"/meetings/{mid}/recap").text   # not duplicated on the page


def test_a_new_recap_replaces_open_suggestions_but_keeps_what_was_accepted(world, admin, clock, model):
    client = model(recap_with(TODO, {"kind": "new_issue", "title": "Nursery needs a sitter", "reason": "r"}),
                   recap_with({"kind": "new_issue", "title": "Choir robes are worn", "reason": "r"}))
    mid = hold(admin, clock)
    generate(admin, mid)
    accept(admin, mid, rows(mid)[0], title="Call the roofer", owner_id=str(world["mia"]))
    generate(admin, mid)
    assert [(p.title, p.status) for p in rows(mid)] == [("Call the roofer", "accepted"), ("Choir robes are worn", "pending")]


def test_deleting_the_recap_drops_open_suggestions_but_not_what_was_done(world, admin, clock, model):
    mid, _ = made(world, admin, clock, model, TODO, {"kind": "new_issue", "title": "Nursery needs a sitter", "reason": "r"})
    accept(admin, mid, rows(mid)[0], title="Call the roofer", owner_id=str(world["mia"]))
    admin.post(f"/meetings/{mid}/recap/ai/delete")
    assert summary_of(mid) is None
    assert [(p.title, p.status) for p in rows(mid)] == [("Call the roofer", "accepted")]


def test_deleting_a_meeting_deletes_its_suggestions(world, admin, clock, model):
    mid, _ = made(world, admin, clock, model, TODO)
    assert admin.delete(f"/meetings/{mid}").status_code == 200
    assert rows(mid) == []


def test_a_recap_with_no_suggestions_shows_no_card(world, admin, clock, model):
    mid, _ = made(world, admin, clock, model)
    assert "Suggested actions" not in admin.get(f"/meetings/{mid}/recap").text
