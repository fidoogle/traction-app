"""The browser recorder: who may send audio, what goes to the speech-to-text service, that
neither audio nor words are kept, the hand-off to the recap preview, and the PWA files."""

import logging

import httpx
import pytest
from sqlalchemy import select, text

from app.config import settings
from app.core import stt
from app.db import SessionLocal
from app.models import Base, Meeting, MeetingSummary
from test_meeting_recap_ai import hold

AUDIO = b"RIFFfakeaudio-zebrafish-bytes"
MIME = "audio/webm;codecs=opus"


class _Seen(list):
    """What the vendor was sent, plus `answer(response)` to change what it replies."""


@pytest.fixture()
def vendor(monkeypatch):
    """A scripted speech-to-text service. `seen` records what it was sent."""
    monkeypatch.setattr(settings, "openai_api_key", "test-stt-key")
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    seen = _Seen()
    reply = {"response": httpx.Response(200, json={"text": "We decided to move VBS to July."})}

    def post(client, audio, kind, data):
        seen.append({"audio": audio, "kind": kind, "data": data})
        return reply["response"]

    monkeypatch.setattr(stt, "_post", post)

    def answer(response):
        reply["response"] = response

    seen.answer = answer
    return seen


def send(browser, body=AUDIO, content_type=MIME):
    return browser.post("/meetings/session/audio", content=body, headers={"Content-Type": content_type})


def running(admin, clock):
    admin.post("/meetings/session/start")
    clock(30)


# --- who can record ---------------------------------------------------------------------------


def test_without_a_key_recording_is_not_offered(world, admin, clock, monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "")
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    running(admin, clock)
    assert send(admin).status_code == 409
    assert "isn't set up" in admin.get("/meetings/session/recorder").text
    assert "Record audio" not in admin.get("/").text


def test_the_recorder_link_shows_while_a_meeting_runs(world, admin, clock, vendor):
    running(admin, clock)
    assert "Record audio" in admin.get("/").text
    page = admin.get("/meetings/session/recorder").text
    assert 'id="rec-toggle"' in page and "/static/recorder.js" in page


def test_the_recorder_page_says_when_no_meeting_is_running(world, admin, vendor):
    page = admin.get("/meetings/session/recorder").text
    assert "No meeting is running" in page and 'id="rec-toggle"' not in page


def test_only_team_admins_may_use_it(world, login, admin, clock, vendor):
    running(admin, clock)
    mia = login("mia")
    mia.switch_team(world["team_alpha"])
    assert mia.get("/meetings/session/recorder").status_code == 403
    assert send(mia).status_code == 403
    assert len(vendor) == 0


def test_signed_out_audio_goes_nowhere(world, vendor):
    from conftest import Browser

    anon = Browser()
    anon.get("/login")
    # A plain fetch() carries no HX-Request header; it is sent to the sign-in page.
    res = anon.post("/meetings/session/audio", content=AUDIO, headers={"Content-Type": MIME, "HX-Request": "false"})
    assert res.status_code == 303 and res.headers["location"] == "/login"
    assert len(vendor) == 0


def test_audio_needs_a_running_meeting(world, admin, vendor):
    assert send(admin).status_code == 409
    assert len(vendor) == 0


# --- what is sent and returned ----------------------------------------------------------------


def test_a_segment_comes_back_as_words(world, admin, clock, vendor):
    running(admin, clock)
    res = send(admin)
    assert res.status_code == 200 and res.json() == {"text": "We decided to move VBS to July."}
    sent = vendor[0]
    assert sent["audio"] == AUDIO and sent["kind"] == "audio/webm"
    # Only the model, a format and a generic hint go along: no names or church data.
    assert set(sent["data"]) == {"model", "response_format", "prompt", "language"}
    assert "Ada" not in str(sent["data"]) and "Alpha" not in str(sent["data"])


def test_the_request_to_the_vendor_is_a_multipart_upload_with_the_key(world, monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "test-stt-key")
    captured = {}

    def handler(request: httpx.Request):
        captured["auth"] = request.headers["authorization"]
        captured["body"] = request.read()
        return httpx.Response(200, json={"text": "  Hello there.  "})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert stt.transcribe(AUDIO, "audio/mp4", client=client) == "Hello there."
    assert captured["auth"] == "Bearer test-stt-key"
    assert b'filename="segment.mp4"' in captured["body"] and AUDIO in captured["body"]


def test_silence_hallucinations_are_dropped(world, admin, clock, vendor):
    running(admin, clock)
    vendor.answer(httpx.Response(200, json={"text": "Thank you."}))
    assert send(admin).json() == {"text": ""}


def test_odd_requests_are_refused_before_the_vendor(world, admin, clock, vendor):
    running(admin, clock)
    assert send(admin, content_type="video/mp4").status_code == 415
    assert send(admin, body=b"x" * (stt.MAX_BYTES + 1)).status_code == 413
    assert send(admin, body=b"").json() == {"text": ""}
    assert len(vendor) == 0


def test_a_meeting_can_only_send_so_much(world, admin, clock, vendor, monkeypatch):
    monkeypatch.setattr(settings, "stt_max_segments_per_meeting", 2)
    running(admin, clock)
    assert [send(admin).status_code for _ in range(3)] == [200, 200, 429]


@pytest.mark.parametrize(
    "response, message",
    [
        (httpx.Response(401, json={"error": "bad key sk-secret"}), "key was refused"),
        (httpx.Response(429, json={}), "busy or out of credit"),
        (httpx.Response(500, text="boom"), "status 500"),
        (httpx.Response(200, text="not json"), "unreadable"),
    ],
)
def test_vendor_failures_are_explained_without_leaking(world, admin, clock, vendor, response, message):
    running(admin, clock)
    vendor.answer(response)
    res = send(admin)
    assert res.status_code == 502 and message in res.json()["detail"]
    assert "sk-secret" not in res.text and "zebrafish" not in res.text


def test_a_vendor_that_cannot_be_reached_is_reported_by_type_only(world, admin, clock, monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "k")
    monkeypatch.setattr(settings, "anthropic_api_key", "k")

    def down(client, audio, kind, data):
        raise httpx.ConnectError("zebrafish-secret")

    monkeypatch.setattr(stt, "_post", down)
    running(admin, clock)
    res = send(admin)
    assert res.status_code == 502 and "ConnectError" in res.json()["detail"]
    assert "zebrafish" not in res.text


def test_neither_audio_nor_words_are_stored_or_logged(world, admin, clock, vendor, caplog):
    running(admin, clock)
    vendor.answer(httpx.Response(200, json={"text": "the zebrafish-words are secret"}))
    caplog.set_level(logging.DEBUG)
    send(admin)
    vendor.answer(httpx.Response(500, text="zebrafish-words"))
    send(admin)
    assert "zebrafish" not in caplog.text
    with SessionLocal() as db:
        for table in Base.metadata.sorted_tables:
            rows = db.execute(text(f'select t::text from "{table.name}" t')).scalars().all()
            assert not any("zebrafish" in r for r in rows), f"{table.name} holds the recording"


# --- handing the text to the recap -------------------------------------------------------------

RECORDED = (
    "[0:00:30] Welcome everyone, good news today.\n"
    "[0:06:00] All rocks are on track except the roof.\n"
    "[0:08:00] We decided to move VBS to July.\n"
)


def test_recorded_text_opens_the_recap_preview_and_nothing_is_sent_yet(world, admin, clock, vendor):
    mid = hold(admin, clock)
    res = admin.post(f"/meetings/{mid}/recap/recorded", data={"transcript": RECORDED})
    assert res.status_code == 200
    assert "<h1>Meeting recap</h1>" in res.text and "Send to the AI" in res.text
    assert "text with times" in res.text
    # Timed from the meeting's start, so the steps line up with no nudging.
    assert "Segue" in res.text
    with SessionLocal() as db:
        assert db.scalar(select(MeetingSummary)) is None


def test_the_hand_off_waits_for_the_meeting_to_finish(world, admin, clock, vendor):
    running(admin, clock)
    with SessionLocal() as db:
        meeting_id = db.scalar(select(Meeting.id).where(Meeting.started_at.is_not(None)))
    res = admin.post(f"/meetings/{meeting_id}/recap/recorded", data={"transcript": RECORDED})
    assert res.status_code == 409 and "Finish the meeting" in res.json()["detail"]


def test_the_hand_off_needs_the_ai_and_a_readable_transcript_and_an_admin(world, login, admin, clock, vendor, monkeypatch):
    mid = hold(admin, clock)
    assert admin.post(f"/meetings/{mid}/recap/recorded", data={"transcript": "   "}).status_code == 422
    mia = login("mia")
    assert mia.post(f"/meetings/{mid}/recap/recorded", data={"transcript": RECORDED}).status_code == 403
    monkeypatch.setattr(settings, "anthropic_api_key", "")
    assert admin.post(f"/meetings/{mid}/recap/recorded", data={"transcript": RECORDED}).status_code == 409


# --- installable app -----------------------------------------------------------------------------


def test_the_app_can_be_installed(world, admin):
    manifest = admin.get("/manifest.webmanifest")
    assert manifest.status_code == 200 and manifest.headers["content-type"].startswith("application/manifest+json")
    body = manifest.json()
    assert body["display"] == "standalone" and body["start_url"] == "/"
    sizes = {i["sizes"] for i in body["icons"]}
    assert {"192x192", "512x512"} <= sizes
    for icon in body["icons"]:
        assert admin.get(icon["src"]).status_code == 200
    worker = admin.get("/sw.js")
    assert worker.status_code == 200 and "javascript" in worker.headers["content-type"]
    assert worker.headers["cache-control"] == "no-cache"
    assert "caches." not in worker.text   # holds nothing
    assert 'rel="manifest"' in admin.get("/").text
