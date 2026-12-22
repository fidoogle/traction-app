"""When each step's clock ran, the recap page, and the decisions/notes field."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core import meeting_session
from app.db import SessionLocal
from app.models import Meeting, MeetingStepRun

T0 = datetime(2026, 10, 12, 15, 0, 0, tzinfo=timezone.utc)


@pytest.fixture()
def clock(monkeypatch):
    state = {"now": T0}
    monkeypatch.setattr(meeting_session, "now_utc", lambda: state["now"])

    def advance(seconds):
        state["now"] += timedelta(seconds=seconds)

    return advance


@pytest.fixture()
def admin(world, login):
    browser = login("admin")
    browser.switch_team(world["team_alpha"])
    return browser


def runs_of(team_id):
    with SessionLocal() as db:
        meeting = db.scalar(select(Meeting).where(Meeting.team_id == team_id, Meeting.started_at.is_not(None)))
        runs = db.scalars(
            select(MeetingStepRun).where(MeetingStepRun.meeting_id == meeting.id).order_by(MeetingStepRun.started_at)
        ).all()
        return meeting.id, [(r.step, r.started_at, r.ended_at) for r in runs]


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def held_meeting(admin, clock):
    """Segue 0:00-5:10; Rocks 5:10-7:10, paused 30s, run again 7:40-8:40."""
    admin.post("/meetings/session/start")
    clock(310)
    admin.post("/meetings/session/steps/0/stop")   # moves on to Rocks
    clock(120)
    admin.post("/meetings/session/steps/1/toggle")  # pause
    clock(30)
    admin.post("/meetings/session/steps/1/toggle")  # run again
    clock(60)
    admin.post("/meetings/session/stop")
    admin.post("/meetings/session/finish")


def test_every_stretch_a_clock_ran_is_recorded(world, admin, clock):
    held_meeting(admin, clock)
    _, runs = runs_of(world["team_alpha"])
    assert runs == [
        (0, at(0), at(310)),
        (1, at(310), at(430)),
        (1, at(460), at(520)),
    ]


def test_resuming_a_stopped_meeting_opens_a_new_run(world, admin, clock):
    admin.post("/meetings/session/start")
    clock(60)
    admin.post("/meetings/session/stop")
    clock(600)  # the break doesn't count
    admin.post("/meetings/session/resume")
    clock(30)
    admin.post("/meetings/session/stop")
    _, runs = runs_of(world["team_alpha"])
    assert runs == [(0, at(0), at(60)), (0, at(660), at(690))]


def test_deleting_a_meeting_takes_its_runs_with_it(world, admin, clock):
    held_meeting(admin, clock)
    meeting_id, runs = runs_of(world["team_alpha"])
    assert runs
    assert admin.delete(f"/meetings/{meeting_id}").status_code == 200
    with SessionLocal() as db:
        assert db.scalars(select(MeetingStepRun).where(MeetingStepRun.meeting_id == meeting_id)).all() == []


def test_the_recap_page_shows_time_used_and_when_each_step_ran(world, admin, clock):
    held_meeting(admin, clock)
    meeting_id, _ = runs_of(world["team_alpha"])
    page = admin.get(f"/meetings/{meeting_id}/recap").text
    assert "Meeting recap" in page and "Alpha" in page
    assert "5:10" in page and "(over by 0:10)" in page          # Segue ran 10s over its 5 minutes
    assert "Not reached" in page                                # Scorecard and later never started
    assert "<strong>8:10</strong> of 90:00" in page                # 5:10 + 3:00; the 30s pause isn't counted
    # The Meetings page links to it only for meetings that were held.
    assert f'href="/meetings/{meeting_id}/recap"' in admin.get("/meetings").text


def test_the_recap_is_for_the_team_only(world, login, admin, clock):
    held_meeting(admin, clock)
    meeting_id, _ = runs_of(world["team_alpha"])
    assert login("mia").get(f"/meetings/{meeting_id}/recap").status_code == 200   # on Alpha
    assert login("vic").get(f"/meetings/{meeting_id}/recap").status_code == 200
    assert login("max").get(f"/meetings/{meeting_id}/recap").status_code == 404   # Charlie only


def test_a_meeting_that_was_not_held_has_no_recap(world, admin):
    with SessionLocal() as db:
        scheduled = Meeting(team_id=world["team_alpha"], scheduled_start=at(86400))
        db.add(scheduled)
        db.commit()
        meeting_id = scheduled.id
    assert admin.get(f"/meetings/{meeting_id}/recap").status_code == 404
    assert f"/meetings/{meeting_id}/recap" not in admin.get("/meetings").text


def test_team_admins_save_notes_and_the_team_reads_them(world, login, admin, clock):
    held_meeting(admin, clock)
    meeting_id, _ = runs_of(world["team_alpha"])
    resp = admin.post(f"/meetings/{meeting_id}/notes", data={"notes": "  Decided: VBS moves to July.\nBudget: $2,000  "})
    assert resp.status_code == 200 and "Saved." in resp.text
    with SessionLocal() as db:
        assert db.get(Meeting, meeting_id).decisions == "Decided: VBS moves to July.\nBudget: $2,000"
    member = login("mia").get(f"/meetings/{meeting_id}/recap").text
    assert "VBS moves to July" in member and "meeting-notes-text" not in member
    assert "meeting-notes-text" in admin.get(f"/meetings/{meeting_id}/recap").text
    # Clearing them is allowed.
    admin.post(f"/meetings/{meeting_id}/notes", data={"notes": "   "})
    with SessionLocal() as db:
        assert db.get(Meeting, meeting_id).decisions is None


def test_only_admins_of_the_team_can_save_notes_and_they_have_a_size_limit(world, login, admin, clock):
    held_meeting(admin, clock)
    meeting_id, _ = runs_of(world["team_alpha"])
    assert login("mia").post(f"/meetings/{meeting_id}/notes", data={"notes": "x"}).status_code == 403
    assert login("max").post(f"/meetings/{meeting_id}/notes", data={"notes": "x"}).status_code == 404
    assert admin.post(f"/meetings/{meeting_id}/notes", data={"notes": "x" * 10_001}).status_code == 422


def test_notes_are_escaped(world, admin, clock):
    held_meeting(admin, clock)
    meeting_id, _ = runs_of(world["team_alpha"])
    admin.post(f"/meetings/{meeting_id}/notes", data={"notes": "<script>alert(1)</script>"})
    assert "<script>alert(1)</script>" not in admin.get(f"/meetings/{meeting_id}/recap").text
