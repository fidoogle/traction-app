"""The chat HTTP endpoints (app/web/chat_routes.py)."""

import json
import uuid

import pytest

from app.chat import agent
from app.config import settings
from fixtures_chat import FakeClient, says


@pytest.fixture()
def fake(monkeypatch):
    """Chat configured, with a scripted model. Call fake(<messages>) to set the script."""
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    holder = {}

    def use(*script):
        holder["client"] = FakeClient(*script)
        monkeypatch.setattr(agent, "get_client", lambda: holder["client"])
        return holder["client"]

    use.holder = holder
    return use


def events_of(response):
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    out = []
    for block in response.text.split("\n\n"):
        if block.startswith("data: "):
            out.append(json.loads(block[len("data: "):]))
    return out


def ask(browser, text, thread_id=None):
    body = {"text": text}
    if thread_id:
        body["thread_id"] = thread_id
    return browser.post("/chat/messages", json=body)


def test_a_question_streams_back_events(world, login, fake):
    fake(says("Hello from the assistant."))
    resp = ask(login("mia"), "Hi there")
    assert resp.headers["cache-control"] == "no-cache, no-transform"
    assert resp.headers["x-accel-buffering"] == "no"
    events = events_of(resp)
    assert [e["type"] for e in events] == ["thread", "text", "text", "done"]
    assert "".join(e["text"] for e in events if e["type"] == "text") == "Hello from the assistant."


def test_the_stream_answers_as_the_signed_in_person(world, login, fake):
    from fixtures_chat import calls

    client = fake(calls(("search_rocks", {})), says("ok"))
    events_of(ask(login("max"), "rocks?"))
    result = client.requests[1]["messages"][2]["content"][0]["content"]
    assert "charlie rock" in result and "alpha rock" not in result and "bravo rock" not in result


def test_sign_in_and_csrf_are_required(world, login, fake):
    from conftest import Browser

    fake(says("x"))
    anonymous = Browser()
    assert anonymous.post("/chat/messages", json={"text": "hi"}).status_code == 403  # no CSRF cookie
    anonymous.client.get("/login")  # picks up the cookie, but is still not signed in

    def sent_to_login(resp):
        # The app's normal answer to a signed-out request: a redirect (an htmx one for htmx-style calls).
        return resp.status_code == 303 or resp.headers.get("hx-redirect") == "/login"

    resp = anonymous.post("/chat/messages", json={"text": "hi"})
    assert sent_to_login(resp) and not resp.headers.get("content-type", "").startswith("text/event-stream")
    assert sent_to_login(anonymous.get("/chat/threads"))
    assert anonymous.client.get("/chat/threads").status_code == 303  # a plain fetch gets a real redirect
    from app.db import SessionLocal
    from app.models import ChatThread

    with SessionLocal() as db:
        assert db.query(ChatThread).count() == 0
    mia = login("mia")
    no_header = mia.client.post("/chat/messages", json={"text": "hi"},
                                headers={"X-CSRF-Token": "wrong"})
    assert no_header.status_code == 403


@pytest.mark.parametrize("body", [{}, {"text": ""}, {"text": "   "}, {"text": "x" * 4001},
                                  {"text": "hi", "thread_id": "nope"}])
def test_bad_questions_are_rejected_before_streaming(world, login, fake, body):
    fake(says("x"))
    assert login("mia").post("/chat/messages", json=body).status_code == 422


def test_unknown_or_foreign_thread_is_404(world, login, fake):
    fake(says("one"), says("two"))
    mia = login("mia")
    thread = events_of(ask(mia, "Mine"))[0]["thread_id"]
    assert ask(mia, "again", str(uuid.uuid4())).status_code == 404
    assert ask(login("admin"), "snoop", thread).status_code == 404


def test_not_configured_is_an_event_not_a_crash(world, login, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    assert login("mia").get("/chat/status").json() == {"configured": False}
    events = events_of(ask(login("mia"), "Hi"))
    assert events == [{"type": "error", "text": agent.NOT_CONFIGURED}]


def test_status_when_configured(world, login, fake):
    assert login("mia").get("/chat/status").json() == {"configured": True}


def test_threads_list_show_and_delete_are_private(world, login, fake):
    fake(says("a"), says("b"))
    mia, admin = login("mia"), login("admin")
    t1 = events_of(ask(mia, "First question"))[0]["thread_id"]
    assert admin.get("/chat/threads").json() == []

    listed = mia.get("/chat/threads").json()
    assert [(t["id"], t["title"]) for t in listed] == [(t1, "First question")]

    shown = mia.get(f"/chat/threads/{t1}").json()
    assert shown["title"] == "First question"
    assert shown["messages"] == [
        {"role": "user", "text": "First question"},
        {"role": "assistant", "text": "a", "links": []},
    ]
    assert admin.get(f"/chat/threads/{t1}").status_code == 404
    assert admin.delete(f"/chat/threads/{t1}").status_code == 404
    assert mia.get(f"/chat/threads/{uuid.uuid4()}").status_code == 404

    assert mia.delete(f"/chat/threads/{t1}").status_code == 204
    assert mia.get(f"/chat/threads/{t1}").status_code == 404
    assert mia.get("/chat/threads").json() == []


def test_the_context_note_is_not_shown_back_to_the_person(world, login, fake):
    fake(says("a"))
    mia = login("mia")
    t = events_of(ask(mia, "Question?"))[0]["thread_id"]
    text = json.dumps(mia.get(f"/chat/threads/{t}").json())
    assert "Context from the app" not in text and "Mia Member" not in text


def test_deleting_a_person_deletes_their_chats(world, login, fake):
    from app.db import SessionLocal
    from app.models import ChatMessage, ChatThread, User

    fake(says("a"))
    events_of(ask(login("vic"), "hello"))
    with SessionLocal() as db:
        assert db.query(ChatThread).count() == 1
        db.delete(db.get(User, world["vic"]))
        db.commit()
        assert db.query(ChatThread).count() == 0 and db.query(ChatMessage).count() == 0
