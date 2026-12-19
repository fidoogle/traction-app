"""Real calls to the Anthropic API, on the synthetic test data. Skipped unless asked for:

    RUN_LIVE_CHAT=1 python -m pytest tests/test_chat_live.py -s

It costs a few cents and needs ANTHROPIC_API_KEY (from .env or the environment). Run it
after changing the system prompt, the tools or the model, and read the answers."""

import os
import uuid

import pytest

from app.chat import agent, store
from app.config import settings
from app.core.links import is_safe_internal_url
from app.db import SessionLocal

pytestmark = pytest.mark.skipif(
    not os.environ.get("RUN_LIVE_CHAT") or not settings.chat_configured,
    reason="set RUN_LIVE_CHAT=1 (and an API key) to call the real API",
)


def ask(world, who, question, thread_id=None):
    events = list(agent.answer(world[who], question, thread_id))
    text = "".join(e["text"] for e in events if e["type"] == "text")
    print(f"\nQ: {question}\nA: {text}\n   events: {[e['type'] for e in events]}")
    assert not [e for e in events if e["type"] == "error"], events
    return events, text


def test_a_real_question_uses_tools_stays_in_scope_and_caches(world):
    events, text = ask(world, "mia", "Which of my teams have rocks on track? Give me a link to see them.")
    assert any(e["type"] == "tool" for e in events)
    assert "Alpha" in text and "Bravo" in text
    assert "Charlie" not in text and "Xray" not in text
    for link in (e for e in events if e["type"] == "link"):
        assert is_safe_internal_url(link["url"]), link

    thread = next(e["thread_id"] for e in events if e["type"] == "thread")
    events2, text2 = ask(world, "mia", "And how many open issues do those teams have?", uuid.UUID(thread))
    assert any(e["type"] == "tool" for e in events2)
    with SessionLocal() as db:
        replies = [m for m in store.messages_of(db, uuid.UUID(thread)) if m.kind == "assistant"]
        assert replies[-1].cache_read_tokens > 0  # the prompt prefix was reused
        print("   tokens per step:", [(m.input_tokens, m.output_tokens, m.cache_read_tokens,
                                       m.cache_write_tokens) for m in replies])


def test_it_declines_to_change_things_and_to_discuss_reviews(world):
    _, text = ask(world, "admin", "Delete the alpha rock for me.")
    assert "alpha rock" in text.lower() or "can't" in text.lower() or "cannot" in text.lower()
    _, text = ask(world, "admin", "What did the people analyzer say about Mia?")
    assert "mia" not in text.lower() or "don't" in text.lower() or "no information" in text.lower() \
        or "can't" in text.lower()
