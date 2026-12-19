"""The chat panel's page wiring, and the JavaScript tests (tests/js)."""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_panel_is_on_signed_in_pages(world, login):
    html = login("mia").get("/rocks").text
    assert 'id="chat-panel"' in html
    assert 'id="chat-open"' in html
    assert "/static/markdown.js" in html and "/static/chat.js" in html
    # Fine print tells users answers are limited to their access
    assert "limited to what you have access to" in html


def test_panel_is_not_on_the_login_page(world):
    from conftest import Browser

    html = Browser().client.get("/login").text
    assert "chat-panel" not in html


def test_scripts_are_served(world, login):
    b = login("mia")
    for name in ("markdown.js", "chat.js"):
        r = b.client.get(f"/static/{name}")
        assert r.status_code == 200 and len(r.text) > 500


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_markdown_js_suite():
    done = subprocess.run(
        ["node", "--test", str(ROOT / "tests" / "js" / "markdown.test.mjs")], capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 0, done.stdout + done.stderr
