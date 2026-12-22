"""Fixtures shared by the meeting recap and suggestion tests: a controllable clock, a scripted
model, and a logged-in team admin."""

from datetime import datetime, timedelta, timezone

import pytest

from app.chat import agent
from app.config import settings
from app.core import meeting_session
from fixtures_chat import FakeClient

T0 = datetime(2026, 10, 12, 15, 0, 0, tzinfo=timezone.utc)   # 10:00 AM in the church's zone


@pytest.fixture()
def clock(monkeypatch):
    state = {"now": T0}
    monkeypatch.setattr(meeting_session, "now_utc", lambda: state["now"])

    def advance(seconds):
        state["now"] += timedelta(seconds=seconds)

    return advance


@pytest.fixture()
def model(monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    monkeypatch.setattr(settings, "chat_monthly_token_budget", 0)

    def use(*script):
        client = FakeClient(*script)
        monkeypatch.setattr(agent, "get_client", lambda: client)
        return client

    return use


@pytest.fixture()
def admin(world, login):
    browser = login("admin")
    browser.switch_team(world["team_alpha"])
    return browser
