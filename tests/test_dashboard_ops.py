"""The admin's "How the app is running" strip, and the usage table behind the budget."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.chat import agent, store
from app.config import settings
from app.db import SessionLocal
from app.models import AiUsage, ChatThread, NotificationLog
from fixtures_chat import FakeClient, says

STRIP = "How the app is running"


def page(browser) -> str:
    return browser.get("/").text


def chat(world, who, usage=(100, 50, 0, 0)):
    list(agent.answer(world[who], "hello", client=FakeClient(says("hi", usage=usage))))


def test_only_an_admin_on_all_teams_sees_the_strip(world, login):
    assert STRIP in page(login("admin"))
    for who in ("mia", "vic", "max"):
        assert STRIP not in page(login(who))
    admin = login("admin")
    admin.switch_team(world["team_alpha"])
    assert STRIP not in page(admin)


def test_each_chat_step_is_counted_and_shown(world, login, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    monkeypatch.setattr(settings, "chat_monthly_token_budget", 1000)
    chat(world, "mia")
    html = page(login("admin"))
    assert "150</strong> tokens of 1,000 (15%)" in html
    assert "Chat" in html and "1 call by 1 person" in html
    assert "ops-warn" not in html


def test_the_strip_warns_near_and_at_the_limit(world, login, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    monkeypatch.setattr(settings, "chat_monthly_token_budget", 180)
    chat(world, "mia")  # 150 of 180 = 83%
    html = page(login("admin"))
    assert "ops-warn" in html and "Nearing the monthly limit" in html
    chat(world, "max")  # 300 of 180
    assert "limit has been reached" in page(login("admin"))


def test_usage_outlives_the_chats_that_caused_it(world, login, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    chat(world, "mia")
    with SessionLocal() as db:
        for thread in db.scalars(select(ChatThread)):
            db.delete(thread)
        db.commit()
        assert db.scalars(select(ChatThread)).all() == []
        assert store.tokens_this_month(db, world["org"]) == 150  # still counted for the budget


def test_another_organizations_usage_is_never_counted_or_shown(world, login, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    with SessionLocal() as db:
        db.add(AiUsage(org_id=world["org2"], user_id=world["other"], kind="chat", input_tokens=9999))
        db.commit()
        assert store.tokens_this_month(db, world["org"]) == 0
    assert "9,999" not in page(login("admin"))


def test_last_month_is_reported_separately(world, login, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    last_month = store.month_start() - timedelta(days=3)
    with SessionLocal() as db:
        db.add(AiUsage(org_id=world["org"], user_id=world["mia"], kind="chat", input_tokens=700,
                       created_at=last_month))
        db.commit()
        assert store.tokens_this_month(db, world["org"]) == 0
    assert "Last month: 700 tokens" in page(login("admin"))


def test_old_usage_rows_are_pruned_after_a_year_plus(world):
    with SessionLocal() as db:
        db.add(AiUsage(org_id=world["org"], kind="chat", input_tokens=1,
                       created_at=datetime.now(timezone.utc) - timedelta(days=500)))
        db.add(AiUsage(org_id=world["org"], kind="chat", input_tokens=1))
        db.commit()
        assert store.prune_old_usage(db) == 1


def test_without_a_key_the_strip_says_the_assistant_is_off(world, login, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    assert "not set up (no API key)" in page(login("admin"))


def test_failed_emails_are_counted_and_point_to_settings(world, login, monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "mail.example.org")
    monkeypatch.setattr(settings, "smtp_from_address", "app@example.org")
    monkeypatch.setattr(settings, "base_url", "https://app.example.org")
    with SessionLocal() as db:
        db.add_all([
            NotificationLog(user_id=world["mia"], key="weekly_digest", status="failed", error="boom"),
            NotificationLog(user_id=world["max"], key="weekly_digest", status="sent"),
            # another organization's failure must not be counted
            NotificationLog(user_id=world["other"], key="weekly_digest", status="failed", error="x"),
        ])
        db.commit()
    html = page(login("admin"))
    assert "1 sent in the last 24 hours" in html
    assert "1 failed in the last 24 hours, 1 in the last 7 days" in html and 'href="/settings"' in html


def test_email_not_set_up_is_said_plainly(world, login, monkeypatch):
    monkeypatch.setattr(settings, "smtp_host", "")
    assert "Email is not set up" in page(login("admin"))
