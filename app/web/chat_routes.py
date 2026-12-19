"""The chat assistant's endpoints (see PLAN-CHAT.md).

A thread belongs to the person who started it; every lookup here filters on the signed-in
user, and another person's thread is simply a 404. Answers stream back as server-sent
events (events are described in app/chat/agent.py).
"""

import json
import uuid
from typing import Iterator, Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.chat import agent, store
from app.config import settings
from app.models import User
from app.web.deps import get_current_user_web

router = APIRouter(prefix="/chat")


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=store.MAX_QUESTION_CHARS)
    thread_id: Optional[uuid.UUID] = None


def _sse(events: Iterator[dict]) -> Iterator[str]:
    for event in events:
        yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


@router.get("/status")
def status(current_user: User = Depends(get_current_user_web)):
    return {"configured": settings.chat_configured}


@router.get("/threads")
def threads(db: Session = Depends(get_db), current_user: User = Depends(get_current_user_web)):
    return [
        {"id": str(t.id), "title": t.title, "updated_at": t.updated_at.isoformat()}
        for t in store.list_threads(db, current_user.id)
    ]


@router.get("/threads/{thread_id}")
def thread(
    thread_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
):
    found = store.get_thread(db, current_user.id, thread_id)
    if found is None:
        raise HTTPException(status_code=404)
    return {
        "id": str(found.id),
        "title": found.title,
        "messages": store.display_messages(store.messages_of(db, found.id)),
    }


@router.delete("/threads/{thread_id}", status_code=204)
def delete_thread(
    thread_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
):
    if not store.delete_thread(db, current_user.id, thread_id):
        raise HTTPException(status_code=404)
    db.commit()
    return Response(status_code=204)


@router.post("/messages")
def send_message(
    body: MessageIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_web),
):
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="Type a question first.")
    if body.thread_id and store.get_thread(db, current_user.id, body.thread_id) is None:
        raise HTTPException(status_code=404)
    # Only the user's id crosses into the stream: it opens its own database sessions,
    # because this request's session is closed before the stream finishes.
    user_id = current_user.id
    return StreamingResponse(
        _sse(agent.answer(user_id, text, body.thread_id)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )

