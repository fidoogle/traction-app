"""One question to the assistant: the loop of model call -> run tools -> model call.

`answer()` is a generator of small event dicts that the route turns into a server-sent
event stream:

  {"type": "thread", "thread_id", "title"}    first, so the page knows which thread
  {"type": "text", "text"}                    a piece of the reply as it is written
  {"type": "tool", "name", "label"}           a lookup is running ("Looking up rocks...")
  {"type": "link", "url", "label", "navigate"} a page to offer (from the open_page tool)
  {"type": "notice", "text"}                  something the person should know
  {"type": "error", "text"}                   it failed; the text is safe to show
  {"type": "done"}                            finished

Every step is saved as it happens, in the exact shape the API takes, so a conversation can
be continued later. The model's own blocks (including thinking) are stored as returned and
sent back unchanged. Tool calls run on a fresh read-only session each step (chat/context.py).
"""

import logging
import uuid
from typing import Any, Iterator, Optional

import anthropic
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.chat import store, tools  # noqa: F401  (importing tools registers them)
from app.chat.context import ChatContext
from app.chat.prompt import SYSTEM_PROMPT
from app.chat.registry import definitions, execute
from app.config import settings
from app.core.links import is_safe_internal_url
from app.db import SessionLocal
from app.models import ChatMessage, User

log = logging.getLogger(__name__)

MAX_STEPS = 8  # model calls for one question
MAX_TOKENS = 4096

# What the person sees while a lookup runs.
TOOL_LABELS = {
    "get_my_context": "Checking who you are...",
    "list_teams": "Looking up teams...",
    "list_people": "Looking up people...",
    "search_rocks": "Searching rocks...",
    "get_rock": "Reading a rock...",
    "list_scorecards": "Looking up scorecards...",
    "get_scorecard": "Reading a scorecard...",
    "get_measurable_trend": "Checking a measurable's trend...",
    "find_missed_measurables": "Checking missed measurables...",
    "search_issues": "Searching issues...",
    "get_issue": "Reading an issue...",
    "search_todos": "Searching to-dos...",
    "get_todo": "Reading a to-do...",
    "list_meetings": "Looking up meetings...",
    "get_meeting": "Reading a meeting...",
    "get_accountability_chart": "Reading the accountability chart...",
    "get_vto": "Reading the VTO...",
    "get_team_summary": "Summing up the teams...",
    "get_activity": "Checking recent activity...",
    "search_everything": "Searching everything...",
    "open_page": "Preparing a link...",
}

NOT_CONFIGURED = (
    "Chat isn't set up yet. An administrator needs to add an Anthropic API key to this app."
)

_client: Optional[anthropic.Anthropic] = None


def get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=settings.anthropic_api_key, max_retries=2, timeout=120.0)
    return _client


def context_note(ctx: ChatContext) -> str:
    """Facts that change from day to day or person to person. They go in the user's message,
    not the system prompt, so the cached prefix stays identical for everyone."""
    return (
        f"[Context from the app, not typed by the user: today is {ctx.today.strftime('%A')} "
        f"{ctx.today.isoformat()} ({ctx.tz}); current quarter {ctx.quarter}. The user is "
        f"{ctx.user.name} ({ctx.user.role.value}), on: {', '.join(t.name for t in ctx.teams) or 'no teams'}.]"
    )


def _api_history(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    """Saved messages as the API wants them. A trailing assistant message that made tool
    calls we never answered (a stopped stream) is dropped, as the API would reject it."""
    history = [{"role": m.role, "content": m.content} for m in messages]
    if history and history[-1]["role"] == "assistant":
        if any(b.get("type") == "tool_use" for b in history[-1]["content"]):
            history.pop()
    return history


def _usage(final: Any) -> dict[str, int]:
    u = final.usage
    return {
        "input_tokens": u.input_tokens or 0,
        "output_tokens": u.output_tokens or 0,
        "cache_read_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
        "cache_write_tokens": getattr(u, "cache_creation_input_tokens", 0) or 0,
    }


def _friendly(exc: Exception) -> str:
    """Safe text for an API failure; details go to the log, never to the person."""
    if isinstance(exc, anthropic.AuthenticationError):
        return "Chat can't sign in to the AI service. An administrator should check the API key."
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "Chat isn't allowed to use the AI service. An administrator should check the account."
    if isinstance(exc, anthropic.RateLimitError):
        return "The AI service is busy right now. Please try again in a minute."
    if isinstance(exc, (anthropic.APIConnectionError, anthropic.APITimeoutError)):
        return "Couldn't reach the AI service. Please try again in a moment."
    if isinstance(exc, anthropic.BadRequestError):
        return "The AI service refused this request. An administrator should check the account and billing."
    return "Something went wrong talking to the AI service. Please try again."


def answer(
    user_id: uuid.UUID,
    question: str,
    thread_id: Optional[uuid.UUID] = None,
    client: Optional[Any] = None,
) -> Iterator[dict[str, Any]]:
    """Answer one question, saving it and everything the assistant does in reply."""
    question = question.strip()
    if not settings.chat_configured and client is None:
        yield {"type": "error", "text": NOT_CONFIGURED}
        return

    # --- Set up: limits, the thread, and the question itself ---------------------------
    with SessionLocal() as db:
        user = db.scalar(
            select(User).where(User.id == user_id).options(joinedload(User.organization))
        )
        if user is None:
            yield {"type": "error", "text": "Your account wasn't found."}
            return
        thread = store.get_thread(db, user.id, thread_id) if thread_id else None
        if thread_id and thread is None:
            yield {"type": "error", "text": "That conversation wasn't found."}
            return
        try:
            store.check_limits(db, user.org_id, user.id, thread)
        except store.ChatLimit as limit:
            yield {"type": "error", "text": str(limit)}
            return
        ctx = ChatContext.build(db, user)
        note = context_note(ctx)
        if thread is None:
            thread = store.new_thread(db, user.org_id, user.id, question)
        messages = _api_history(store.messages_of(db, thread.id))
        content = [{"type": "text", "text": note}, {"type": "text", "text": question}]
        store.add_message(db, thread, "question", "user", content)
        messages.append({"role": "user", "content": content})
        db.commit()
        thread_id, title = thread.id, thread.title
    yield {"type": "thread", "thread_id": str(thread_id), "title": title}

    client = client or get_client()
    tool_defs = definitions()
    announced_links: set[str] = set()

    try:
        for _step in range(MAX_STEPS):
            params = dict(
                model=settings.chat_model,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                tools=tool_defs,
                messages=messages,
                output_config={"effort": settings.chat_effort},
                cache_control={"type": "ephemeral"},
            )
            try:
                with client.messages.stream(**params) as stream:
                    for piece in stream.text_stream:
                        yield {"type": "text", "text": piece}
                    final = stream.get_final_message()
            except anthropic.APIError as exc:
                log.warning("chat API call failed: %s (request %s)", type(exc).__name__,
                            getattr(exc, "request_id", None))
                yield {"type": "error", "text": _friendly(exc)}
                return

            if final.stop_reason == "refusal":
                # Kept out of the saved history so it can't poison later turns.
                yield {"type": "error", "text": "I can't help with that request."}
                return

            blocks = final.to_dict(exclude_none=True)["content"]
            tool_calls = [b for b in final.content if b.type == "tool_use"]
            usage = _usage(final)
            log.info("chat step: user=%s model=%s stop=%s %s", user_id, final.model,
                     final.stop_reason, usage)

            if final.stop_reason != "tool_use" or not tool_calls:
                with SessionLocal() as db:
                    thread = store.get_thread(db, user_id, thread_id)
                    store.add_message(db, thread, "assistant", "assistant", blocks,
                                      model=final.model, **usage)
                    store.record_usage(db, thread.org_id, user_id, "chat", final.model, usage)
                    db.commit()
                if final.stop_reason == "max_tokens":
                    yield {"type": "notice", "text": "The answer was cut short. Ask me to continue."}
                yield {"type": "done"}
                return

            # --- Run the lookups, then give the results back --------------------------
            for call in tool_calls:
                yield {"type": "tool", "name": call.name,
                       "label": TOOL_LABELS.get(call.name, "Looking things up...")}
            results = []
            with ChatContext.open(user_id) as read_ctx:
                for call in tool_calls:
                    outcome = execute(read_ctx, call.name, call.input)
                    results.append(
                        {"type": "tool_result", "tool_use_id": call.id,
                         "content": outcome.content, "is_error": outcome.is_error}
                    )
                    if call.name == "open_page" and not outcome.is_error:
                        url = outcome.data.get("url", "")
                        if is_safe_internal_url(url) and url not in announced_links:
                            announced_links.add(url)
                            yield {"type": "link", "url": url, "label": outcome.data.get("label", "Open"),
                                   "navigate": bool(outcome.data.get("navigate"))}
            with SessionLocal() as db:
                thread = store.get_thread(db, user_id, thread_id)
                store.add_message(db, thread, "assistant", "assistant", blocks,
                                  model=final.model, **usage)
                store.add_message(db, thread, "tool_results", "user", results)
                store.record_usage(db, thread.org_id, user_id, "chat", final.model, usage)
                db.commit()
            messages.append({"role": "assistant", "content": blocks})
            messages.append({"role": "user", "content": results})

        yield {"type": "notice",
               "text": "That took more lookups than I'm allowed in one go. Try a narrower question."}
        yield {"type": "done"}
    except GeneratorExit:  # the browser went away; what was saved so far stays consistent
        raise
    except Exception:
        log.exception("chat failed")
        yield {"type": "error", "text": "Something went wrong. Please try again."}

