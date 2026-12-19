"""Opt-in: drive the chat panel in a real browser (RUN_BROWSER=1; needs Playwright and Edge or
Chrome). Boots the app on the test database with a scripted model, so no key or network.
Screenshots go to $BROWSER_SHOTS (default: tests/.shots)."""

import os
import socket
import threading
import time
from pathlib import Path

import pytest

from app.chat import agent
from app.config import settings
from fixtures_chat import FakeClient, calls, says

pytestmark = pytest.mark.skipif(not os.environ.get("RUN_BROWSER"), reason="set RUN_BROWSER=1")
SHOTS = Path(os.environ.get("BROWSER_SHOTS", Path(__file__).parent / ".shots"))


@pytest.fixture()
def server(world, monkeypatch):
    import uvicorn

    from app.main import app

    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run, daemon=True); t.start()
    while not srv.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True; t.join(5)


def test_panel_in_a_real_browser(server, world, monkeypatch):
    from playwright.sync_api import sync_playwright

    SHOTS.mkdir(parents=True, exist_ok=True)
    rock = world["rock_alpha"]
    client = FakeClient(
        calls(("open_page", {"view": "rocks", "label": "Alpha rocks"})),
        says("**Alpha** has one rock:\n\n- alpha rock\n\n| Team | Rocks |\n|---|---|\n| Alpha | 1 |\n\n"
             "<img src=x onerror=\"window.__pwned=1\"> [bad](https://evil.example)"),
        says("Second answer."),
    )
    monkeypatch.setattr(agent, "get_client", lambda: client)
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        for scheme in ("light", "dark"):
            ctx = browser.new_context(viewport={"width": 1400, "height": 900}, color_scheme=scheme)
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: m.type == "error" and errors.append(m.text))
            page.goto(server + "/login")
            email = page.locator("input[name=email], input[type=email]").first
            email.fill(os.environ.get("BROWSER_EMAIL", "mia@example.com"))
            page.fill("input[type=password]", "pw-for-tests")
            page.click("button[type=submit]")
            page.wait_for_url(lambda u: "/login" not in u)
            if scheme == "dark":
                client.script[:] = [says("Dark answer.")]
            page.click("#chat-open")
            assert page.locator("#chat-panel").is_visible()
            if scheme == "light":
                page.screenshot(path=str(SHOTS / "1-empty-light.png"))
                page.fill("#chat-input", "Show alpha rocks")
                page.keyboard.press("Enter")
                page.wait_for_selector(".chat-bot table")
                page.wait_for_selector(".chat-link-btn")
                assert page.evaluate("window.__pwned") is None
                assert page.locator(".chat-bot img").count() == 0
                assert page.locator(".chat-bot a[href^='https']").count() == 0
                page.screenshot(path=str(SHOTS / "2-answer-light.png"))
                # Navigate by the link; the panel and conversation must survive.
                page.click(".chat-link-btn")
                page.wait_for_url("**/rocks")
                assert page.locator("#chat-panel").is_visible()
                page.wait_for_selector(".chat-bot table")
                page.screenshot(path=str(SHOTS / "3-after-nav-light.png"))
                # Deep link highlight (Phase 1)
                page.goto(f"{server}/rocks?focus={rock}")
                page.wait_for_timeout(600)
                page.screenshot(path=str(SHOTS / "4-focus-light.png"))
                # History + new chat
                page.click("#chat-history-btn")
                page.wait_for_selector(".chat-history-item")
                page.screenshot(path=str(SHOTS / "5-history-light.png"))
                page.click("#chat-new")
                assert page.locator(".chat-msg").count() == 0
            else:
                page.fill("#chat-input", "hello")
                page.keyboard.press("Enter")
                page.wait_for_selector("text=Dark answer.")
                page.goto(f"{server}/rocks?focus={rock}")
                page.wait_for_timeout(600)
                page.screenshot(path=str(SHOTS / "6-focus-dark.png"))
            ctx.close()
        # Narrow screen: overlay
        ctx = browser.new_context(viewport={"width": 420, "height": 800})
        page = ctx.new_page()
        page.goto(server + "/login")
        page.locator("input[name=email], input[type=email]").first.fill(os.environ.get("BROWSER_EMAIL", "mia@example.com"))
        page.fill("input[type=password]", "pw-for-tests")
        page.click("button[type=submit]")
        page.wait_for_url(lambda u: "/login" not in u)
        page.click("#chat-open")
        page.screenshot(path=str(SHOTS / "7-narrow.png"))
        browser.close()
    assert not errors, errors
