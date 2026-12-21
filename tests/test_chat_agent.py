"""One question to the assistant (app/chat/agent.py, store.py), with a scripted model."""

import json
import uuid
from datetime import datetime, timedelta, timezone

import anthropic
import httpx2 as httpx
import pytest

from app.chat import agent, store
from app.chat.registry import definitions
from app.config import settings
from app.db import SessionLocal
from app.models import ChatMessage, ChatThread
from fixtures_chat import FakeClient, calls, says


def run(world, who, question, client, thread_id=None):
    return list(agent.answer(world[who], question, thread_id, client=client))


def kinds(events):
    return [e["type"] for e in events]


def saved(thread_id):
    with SessionLocal() as db:
        return [(m.kind, m.role, m.content) for m in store.messages_of(db, uuid.UUID(thread_id))]


def thread_of(events):
    return next(e["thread_id"] for e in events if e["type"] == "thread")


def test_a_plain_answer(world):
    client = FakeClient(says("Two rocks are on track.", usage=(120, 30, 0, 100)))
    events = run(world, "mia", "How are our rocks?", client)
    assert kinds(events) == ["thread", "text", "text", "done"]
    assert "".join(e["text"] for e in events if e["type"] == "text") == "Two rocks are on track."
    assert events[0]["title"] == "How are our rocks?"

    (request,) = client.requests
    assert request["model"] == "claude-sonnet-5-5"
    assert request["output_config"] == {"effort": "medium"}
    assert request["cache_control"] == {"type": "ephemeral"}
    assert "thinking" not in request and "tool_choice" not in request
    assert request["system"].startswith("You are the assistant built into a church leadership app")
    assert request["tools"] == definitions()
    # The question carries the app's own context note first, then the typed words.
    (first,) = request["messages"]
    note, question = first["content"]
    assert "today is" in note["text"] and "Mia Member (member)" in note["text"]
    assert "Alpha, Bravo" in note["text"] and "Charlie" not in note["text"]
    assert question["text"] == "How are our rocks?"

    rows = saved(events[0]["thread_id"])
    assert [(k, r) for k, r, _ in rows] == [("question", "user"), ("assistant", "assistant")]
    with SessionLocal() as db:
        reply = store.messages_of(db, uuid.UUID(events[0]["thread_id"]))[1]
        assert (reply.input_tokens, reply.output_tokens, reply.cache_write_tokens) == (120, 30, 100)
        assert reply.model == "claude-sonnet-5-5"


def test_a_lookup_then_an_answer_and_the_model_blocks_are_replayed_unchanged(world):
    client = FakeClient(
        calls(("search_rocks", {"status": "on_track"}), text="Let me look.", thinking=True),
        says("Two rocks."),
    )
    events = run(world, "mia", "Which rocks are on track?", client)
    assert kinds(events) == ["thread", "text", "text", "tool", "text", "text", "done"]
    tool = next(e for e in events if e["type"] == "tool")
    assert tool == {"type": "tool", "name": "search_rocks", "label": "Searching rocks..."}

    second = client.requests[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]
    assistant_blocks = second[1]["content"]
    assert assistant_blocks[0] == {"type": "thinking", "thinking": "", "signature": "sig-123"}
    assert assistant_blocks[2]["type"] == "tool_use" and assistant_blocks[2]["name"] == "search_rocks"
    (result,) = second[2]["content"]
    assert result["type"] == "tool_result" and result["tool_use_id"] == assistant_blocks[2]["id"]
    assert result["is_error"] is False
    data = json.loads(result["content"])
    assert {i["team"] for i in data["items"]} == {"Alpha", "Bravo"}  # Mia's teams only
    assert "charlie" not in result["content"].lower()

    kinds_saved = [k for k, _, _ in saved(events[0]["thread_id"])]
    assert kinds_saved == ["question", "assistant", "tool_results", "assistant"]


def test_a_tool_problem_goes_back_to_the_model_as_an_error(world):
    client = FakeClient(
        calls(("search_rocks", {"owner": "Max"})),  # Max is on a team Mia isn't on
        says("I couldn't find Max on your teams."),
    )
    events = run(world, "mia", "Max's rocks?", client)
    assert "done" in kinds(events) and "error" not in kinds(events)
    (result,) = client.requests[1]["messages"][2]["content"]
    assert result["is_error"] is True and "No person matches" in result["content"]


def test_open_page_becomes_a_link_event_and_a_link_in_the_saved_thread(world):
    client = FakeClient(
        calls(("open_page", {"view": "rocks", "status": "on_track", "label": "See the rocks",
                             "navigate": True})),
        says("Here they are."),
    )
    events = run(world, "mia", "Take me to my on-track rocks", client)
    (link,) = [e for e in events if e["type"] == "link"]
    assert link == {"type": "link", "url": "/rocks?status=on_track", "label": "See the rocks",
                    "navigate": True}
    with SessionLocal() as db:
        shown = store.display_messages(store.messages_of(db, uuid.UUID(thread_of(events))))
    assert shown[0] == {"role": "user", "text": "Take me to my on-track rocks"}
    assert shown[1]["text"] == "Here they are."
    assert shown[1]["links"] == [{"url": "/rocks?status=on_track", "label": "See the rocks"}]


def test_the_same_link_is_offered_once(world):
    call = ("open_page", {"view": "rocks"})
    client = FakeClient(calls(call, call), says("ok"))
    events = run(world, "mia", "links", client)
    assert len([e for e in events if e["type"] == "link"]) == 1


def test_a_follow_up_continues_the_same_thread_with_its_history(world):
    first = FakeClient(says("Alpha has one rock."))
    thread = thread_of(run(world, "mia", "Rocks on Alpha?", first))
    second = FakeClient(says("It is on track."))
    events = run(world, "mia", "And its status?", second, uuid.UUID(thread))
    assert thread_of(events) == thread
    sent = second.requests[0]["messages"]
    assert [m["role"] for m in sent] == ["user", "assistant", "user"]
    assert sent[1]["content"][0]["text"] == "Alpha has one rock."
    assert sent[2]["content"][1]["text"] == "And its status?"


def test_nobody_else_can_continue_your_thread(world):
    thread = thread_of(run(world, "mia", "Hello", FakeClient(says("Hi"))))
    spy = FakeClient()
    events = run(world, "admin", "What did she ask?", spy, uuid.UUID(thread))
    assert events == [{"type": "error", "text": "That conversation wasn't found."}]
    assert spy.requests == []


def test_not_configured_without_a_key_and_nothing_is_saved(world, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    events = list(agent.answer(world["mia"], "Hello"))
    assert events == [{"type": "error", "text": agent.NOT_CONFIGURED}]
    with SessionLocal() as db:
        assert db.query(ChatThread).count() == 0


# --- Failures -------------------------------------------------------------------------

REQUEST = httpx.Request("POST", "http://api.invalid/v1/messages")


def status_error(cls, code):
    return cls("boom with secret key sk-ant-xyz", response=httpx.Response(code, request=REQUEST), body=None)


@pytest.mark.parametrize(
    "error, expected",
    [
        (status_error(anthropic.AuthenticationError, 401), "check the API key"),
        (status_error(anthropic.RateLimitError, 429), "busy right now"),
        (status_error(anthropic.BadRequestError, 400), "billing"),
        (status_error(anthropic.InternalServerError, 500), "Something went wrong"),
        (anthropic.APIConnectionError(request=REQUEST), "Couldn't reach"),
    ],
)
def test_api_failures_are_friendly_and_leak_nothing(world, error, expected):
    events = run(world, "mia", "Hello", FakeClient(error))
    assert kinds(events) == ["thread", "error"]
    assert expected in events[1]["text"]
    assert "sk-ant" not in json.dumps(events)
    # The question is kept; there is no half-made reply.
    assert [k for k, _, _ in saved(events[0]["thread_id"])] == ["question"]


def test_a_bug_is_logged_and_shown_as_a_generic_error(world, caplog):
    class Broken(FakeClient):
        def stream(self, **params):
            raise RuntimeError("internal detail postgres://pw")

    events = run(world, "mia", "Hello", Broken())
    assert events[-1] == {"type": "error", "text": "Something went wrong. Please try again."}
    assert "postgres://pw" not in json.dumps(events) and "internal detail" in caplog.text


def test_a_refusal_is_not_saved_so_it_cannot_poison_the_thread(world):
    events = run(world, "mia", "Something refused", FakeClient(says("", stop="refusal")))
    assert events[-1] == {"type": "error", "text": "I can't help with that request."}
    assert [k for k, _, _ in saved(events[0]["thread_id"])] == ["question"]


def test_a_cut_off_answer_is_saved_with_a_notice(world):
    events = run(world, "mia", "Long one", FakeClient(says("Part of it", stop="max_tokens")))
    assert "notice" in kinds(events) and kinds(events)[-1] == "done"
    assert [k for k, _, _ in saved(events[0]["thread_id"])] == ["question", "assistant"]


def test_too_many_lookups_stops_cleanly_and_the_thread_still_works(world):
    forever = [calls(("list_teams", {})) for _ in range(agent.MAX_STEPS)]
    client = FakeClient(*forever)
    events = run(world, "mia", "Loop", client)
    assert len(client.requests) == agent.MAX_STEPS
    assert [e["type"] for e in events[-2:]] == ["notice", "done"]
    thread = thread_of(events)
    # Every saved tool call has its answer, so the history is valid to send again.
    follow = FakeClient(says("Fine."))
    run(world, "mia", "Try again", follow, uuid.UUID(thread))
    roles = [m["role"] for m in follow.requests[0]["messages"]]
    assert roles[-3:] == ["assistant", "user", "user"]  # results, then the new question


def test_closing_the_stream_mid_lookup_leaves_a_valid_thread(world):
    client = FakeClient(calls(("list_teams", {})), says("never reached"))
    stream = agent.answer(world["mia"], "Hello", client=client)
    seen = []
    for event in stream:
        seen.append(event)
        if event["type"] == "tool":
            stream.close()  # the browser went away
            break
    thread = thread_of(seen)
    assert [k for k, _, _ in saved(thread)] == ["question"]
    follow = FakeClient(says("Back again."))
    run(world, "mia", "Hello again", follow, uuid.UUID(thread))
    assert [m["role"] for m in follow.requests[0]["messages"]] == ["user", "user"]


def test_an_unanswered_tool_call_in_the_history_is_dropped_before_sending(world):
    thread = thread_of(run(world, "mia", "Hi", FakeClient(says("Hello"))))
    with SessionLocal() as db:
        t = db.get(ChatThread, uuid.UUID(thread))
        store.add_message(db, t, "assistant", "assistant", [
            {"type": "tool_use", "id": "toolu_x", "name": "list_teams", "input": {}}])
        db.commit()
    follow = FakeClient(says("ok"))
    run(world, "mia", "More", follow, uuid.UUID(thread))
    sent = follow.requests[0]["messages"]
    assert not any(b.get("type") == "tool_use" for m in sent for b in m["content"]
                   if isinstance(b, dict))


# --- Limits -------------------------------------------------------------------------------


def test_questions_per_hour_are_limited_per_person(world, monkeypatch):
    monkeypatch.setattr(settings, "chat_max_messages_per_user_per_hour", 2)
    for _ in range(2):
        assert "done" in kinds(run(world, "mia", "Hi", FakeClient(says("Hello"))))
    spy = FakeClient()
    events = run(world, "mia", "Again", spy)
    assert events[0]["type"] == "error" and "a lot of questions" in events[0]["text"]
    assert spy.requests == []
    assert "done" in kinds(run(world, "admin", "Hi", FakeClient(says("Hello"))))  # others unaffected


def test_old_questions_do_not_count_against_the_hour(world, monkeypatch):
    monkeypatch.setattr(settings, "chat_max_messages_per_user_per_hour", 1)
    thread = thread_of(run(world, "mia", "Hi", FakeClient(says("Hello"))))
    with SessionLocal() as db:
        for m in db.query(ChatMessage).filter_by(thread_id=uuid.UUID(thread)):
            m.created_at = datetime.now(timezone.utc) - timedelta(hours=2)
        db.commit()
    assert "done" in kinds(run(world, "mia", "Hi again", FakeClient(says("Hello"))))


def test_monthly_budget_applies_to_the_whole_organization(world, monkeypatch):
    monkeypatch.setattr(settings, "chat_monthly_token_budget", 1000)
    run(world, "mia", "Big one", FakeClient(says("ok", usage=(900, 150, 0, 0))))
    events = run(world, "admin", "Me too", FakeClient())
    assert events[0]["type"] == "error" and "this month's allowance" in events[0]["text"]
    # Another organization has its own allowance.
    assert "done" in kinds(run(world, "other", "Hi", FakeClient(says("ok"))))


def test_a_thread_can_only_get_so_long(world, monkeypatch):
    monkeypatch.setattr(store, "MAX_QUESTIONS_PER_THREAD", 1)
    thread = thread_of(run(world, "mia", "One", FakeClient(says("a"))))
    events = run(world, "mia", "Two", FakeClient(), uuid.UUID(thread))
    assert "start a new chat" in events[0]["text"]


# --- Storage --------------------------------------------------------------------------------


def test_threads_are_private_and_deletable(world):
    thread = uuid.UUID(thread_of(run(world, "mia", "Mine", FakeClient(says("yes")))))
    with SessionLocal() as db:
        assert store.get_thread(db, world["mia"], thread) is not None
        assert store.get_thread(db, world["admin"], thread) is None
        assert store.list_threads(db, world["admin"]) == []
        assert store.delete_thread(db, world["admin"], thread) is False
        assert store.delete_thread(db, world["mia"], thread) is True
        db.commit()
        assert db.query(ChatMessage).count() == 0  # messages went with it


def test_old_threads_are_pruned(world):
    old = uuid.UUID(thread_of(run(world, "mia", "Old", FakeClient(says("a")))))
    new = uuid.UUID(thread_of(run(world, "mia", "New", FakeClient(says("b")))))
    with SessionLocal() as db:
        db.get(ChatThread, old).updated_at = datetime.now(timezone.utc) - timedelta(days=100)
        db.commit()
        assert store.prune_old_threads(db, 90) == 1
        db.commit()
        assert db.get(ChatThread, old) is None and db.get(ChatThread, new) is not None


def test_titles_are_the_first_question_trimmed(world):
    long = "word " * 40
    events = run(world, "mia", long, FakeClient(says("a")))
    assert len(events[0]["title"]) <= store.TITLE_CHARS


def test_the_worker_prunes_once_a_day_even_with_email_off(world, monkeypatch):
    from app import worker

    old = uuid.UUID(thread_of(run(world, "mia", "Old", FakeClient(says("a")))))
    with SessionLocal() as db:
        db.get(ChatThread, old).updated_at = datetime.now(timezone.utc) - timedelta(days=100)
        db.commit()
    monkeypatch.setattr(settings, "chat_retention_days", 90)
    monkeypatch.setattr(settings, "smtp_host", "", raising=False)
    state = worker.WorkerState()
    now = datetime.now(timezone.utc)
    worker.tick(state, now)
    with SessionLocal() as db:
        assert db.get(ChatThread, old) is None
    assert state.chat_pruned_on == now.date()

    # Already done today: a new old thread survives until tomorrow's pass.
    again = uuid.UUID(thread_of(run(world, "mia", "Again", FakeClient(says("b")))))
    with SessionLocal() as db:
        db.get(ChatThread, again).updated_at = datetime.now(timezone.utc) - timedelta(days=100)
        db.commit()
    worker.tick(state, now)
    with SessionLocal() as db:
        assert db.get(ChatThread, again) is not None


def test_retention_zero_keeps_everything(world, monkeypatch):
    from app import worker

    old = uuid.UUID(thread_of(run(world, "mia", "Old", FakeClient(says("a")))))
    with SessionLocal() as db:
        db.get(ChatThread, old).updated_at = datetime.now(timezone.utc) - timedelta(days=1000)
        db.commit()
    monkeypatch.setattr(settings, "chat_retention_days", 0)
    worker.prune_chat(worker.WorkerState(), datetime.now(timezone.utc))
    with SessionLocal() as db:
        assert db.get(ChatThread, old) is not None
