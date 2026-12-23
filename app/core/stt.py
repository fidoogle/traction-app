"""Speech-to-text for the meeting recorder.

The browser sends one short audio segment at a time (see app/static/recorder.js). Each is
held in memory for one request, forwarded to the speech-to-text service, and answered with
its text. Nothing here touches the database, the disk or the log: not the audio, not the
words, and error messages carry only a status code.

Only the audio, a language hint and a generic prompt go to the vendor. No names, no church
data.
"""

import httpx

from app.config import settings

URL = "https://api.openai.com/v1/audio/transcriptions"
MAX_BYTES = 8_000_000  # a 45-second Opus segment is a few hundred KB; this is a safety net
TIMEOUT = httpx.Timeout(60.0, connect=10.0)
# A generic hint. It steers spelling toward church vocabulary and says nothing about anyone.
PROMPT = "A church leadership team meeting: rocks, issues, to-dos, scorecard, ministry."

# Browsers record in different containers. Keyed by the media type without parameters.
EXTENSIONS = {
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "mp4",
    "audio/aac": "aac",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
}
# What the model sometimes writes for silence or room noise instead of nothing.
PHANTOMS = {"thank you.", "thanks for watching!", "thank you for watching.", "you", "bye."}


class SttError(Exception):
    """The segment could not be transcribed. The message is shown to the host."""


def media_type(content_type: str) -> str:
    return (content_type or "").split(";")[0].strip().lower()


def supported(content_type: str) -> bool:
    return media_type(content_type) in EXTENSIONS


def transcribe(audio: bytes, content_type: str, client: httpx.Client | None = None) -> str:
    """The words in one audio segment ("" when there are none)."""
    if not settings.stt_configured:
        raise SttError("Recording isn't set up.")
    kind = media_type(content_type)
    if kind not in EXTENSIONS:
        raise SttError("That audio format isn't supported.")
    if not audio:
        return ""
    if len(audio) > MAX_BYTES:
        raise SttError("That audio segment is too large.")
    data = {"model": settings.stt_model, "response_format": "json", "prompt": PROMPT}
    if settings.stt_language:
        data["language"] = settings.stt_language
    try:
        if client is None:
            with httpx.Client(timeout=TIMEOUT) as owned:
                response = _post(owned, audio, kind, data)
        else:
            response = _post(client, audio, kind, data)
    except httpx.HTTPError as exc:
        # The type only: an exception's text can carry the request.
        raise SttError(f"The speech-to-text service could not be reached ({type(exc).__name__}).") from None
    if response.status_code != 200:
        raise SttError(_problem(response.status_code))
    try:
        text = str(response.json().get("text") or "").strip()
    except ValueError:
        raise SttError("The speech-to-text service sent something unreadable.") from None
    return "" if text.lower() in PHANTOMS else text


def _post(client: httpx.Client, audio: bytes, kind: str, data: dict) -> httpx.Response:
    return client.post(
        URL,
        headers={"Authorization": f"Bearer {settings.openai_api_key}"},
        data=data,
        files={"file": (f"segment.{EXTENSIONS[kind]}", audio, kind)},
    )


def _problem(status: int) -> str:
    if status in (401, 403):
        return "The speech-to-text key was refused. Ask an administrator to check it."
    if status == 429:
        return "The speech-to-text service is busy or out of credit. Try again shortly."
    return f"The speech-to-text service failed (status {status})."
