"""Reading a meeting transcript that someone uploaded or pasted, and lining it up with
the meeting's steps.

The app never stores a transcript: it is parsed here, shown back as a preview, and
handed to the AI once. Nothing in this module touches the database or the log.

Understood (whatever the recording service exports):
  - WebVTT and SRT subtitle files (Zoom, Teams, Meet, most recorders): cues with times.
  - Plain text where lines start with a time, "[00:12:34] text" or "12:34 text".
  - Otter-style text: a "Speaker name   12:34" line followed by what they said.
  - Plain text with no times at all. It still works; the AI then decides which step
    each topic belongs to and the result is marked approximate.
Times are measured from the start of the recording.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional, Sequence

MAX_BYTES = 1_000_000
MAX_CHARS = 400_000  # roughly 100,000 tokens: far longer than a 90-minute meeting
MIN_TIMED_LINES = 3  # fewer than this and a stray "10:30" is not treated as a timestamp format


class TranscriptError(Exception):
    """The upload can't be used. The message is shown to the person."""


@dataclass
class Line:
    at: Optional[float]  # seconds from the start of the recording; None if the file has no times
    text: str


@dataclass
class Transcript:
    lines: list[Line]
    fmt: str  # "WebVTT", "SRT", "text with times", "text"
    timestamped: bool
    chars: int = 0
    duration: Optional[float] = None  # seconds, last time seen
    words: int = field(default=0)


_TIME = r"(\d{1,2}):(\d{2})(?::(\d{2}))?"
# "[00:12:34] text", "12:34 - text", "(1:02:03): text". Not "9:05 AM".
_LEADING = re.compile(rf"^\s*[\[(]?{_TIME}(?:[.,]\d+)?[\])]?(?!\s*[AaPp]\.?[Mm])\s*[-–—:]?\s*(.*)$")
# Otter-style header: "Pastor Dave   12:34" on a line of its own.
_HEADER = re.compile(rf"^\s*(.{{1,60}}?)\s{{2,}}{_TIME}\s*$")
_CUE_TIME = re.compile(r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})")
_TAGS = re.compile(r"<[^>]+>")


def _clock_seconds(a: str, b: str, c: Optional[str]) -> int:
    """"12:34" is minutes:seconds; "1:02:03" is hours:minutes:seconds."""
    if c is None:
        return int(a) * 60 + int(b)
    return int(a) * 3600 + int(b) * 60 + int(c)


def decode(raw: bytes) -> str:
    if len(raw) > MAX_BYTES:
        raise TranscriptError(f"That file is too large (the limit is {MAX_BYTES // 1_000_000} MB).")
    for encoding in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            text = raw.decode(encoding)
            break
        except (UnicodeDecodeError, UnicodeError):
            continue
    else:  # pragma: no cover - cp1252 can fail on a few bytes
        raise TranscriptError("That file doesn't look like text.")
    if "\x00" in text:
        raise TranscriptError("That file doesn't look like text.")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _parse_cues(text: str, fmt: str) -> Transcript:
    lines: list[Line] = []
    for block in re.split(r"\n\s*\n", text):
        rows = [r for r in block.split("\n") if r.strip()]
        for i, row in enumerate(rows):
            if "-->" in row:
                match = _CUE_TIME.search(row)
                if match is None:
                    break
                h, m, s, ms = match.groups()
                at = int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000
                body = " ".join(_TAGS.sub("", r).strip() for r in rows[i + 1 :]).strip()
                if body:
                    lines.append(Line(at, body))
                break
    return Transcript(lines=lines, fmt=fmt, timestamped=True)


def _parse_plain(text: str) -> Transcript:
    timed: list[Line] = []
    untimed: list[Line] = []
    current: Optional[float] = None
    matches = 0
    for raw in text.split("\n"):
        row = raw.strip()
        if not row:
            continue
        untimed.append(Line(None, row))
        leading = _LEADING.match(row)
        header = _HEADER.match(row)
        if leading:
            matches += 1
            h, m, s, rest = leading.groups()
            current = _clock_seconds(h, m, s)
            if rest.strip():
                timed.append(Line(current, rest.strip()))
        elif header:
            matches += 1
            name, h, m, s = header.groups()
            current = _clock_seconds(h, m, s)
            timed.append(Line(current, f"{name.strip()}:"))
        else:
            timed.append(Line(current, row))
    if matches >= MIN_TIMED_LINES:
        return Transcript(lines=timed, fmt="text with times", timestamped=True)
    return Transcript(lines=untimed, fmt="text", timestamped=False)


def parse(raw: "bytes | str") -> Transcript:
    """Read an uploaded file's bytes or pasted text. Raises TranscriptError if it is empty,
    too large, or not text."""
    text = decode(raw) if isinstance(raw, (bytes, bytearray)) else raw.replace("\r\n", "\n").replace("\r", "\n")
    text = text.strip("﻿")
    if not text.strip():
        raise TranscriptError("There is no text in that transcript.")
    if len(text) > MAX_CHARS:
        raise TranscriptError(
            f"That transcript is too long ({len(text):,} characters; the limit is {MAX_CHARS:,})."
        )
    head = text.lstrip()[:20]
    if head.startswith("WEBVTT"):
        result = _parse_cues(text, "WebVTT")
    elif re.search(r"^\d+\n\d{2}:\d{2}:\d{2}[,.]\d{3} --> ", text, re.M):
        result = _parse_cues(text, "SRT")
    else:
        result = _parse_plain(text)
    if not result.lines:
        raise TranscriptError("There is no spoken text in that transcript.")
    result.chars = sum(len(line.text) for line in result.lines)
    result.words = sum(len(line.text.split()) for line in result.lines)
    times = [line.at for line in result.lines if line.at is not None]
    result.duration = max(times) if times else None
    return result


# --- lining up with the meeting's steps -----------------------------------------------------


def step_at(instant: datetime, runs: Sequence) -> Optional[int]:
    """The step whose clock was running at `instant`. A moment between runs (a pause,
    or talk before the clock started or after it stopped) goes to the step that ran
    just before it, or the first step if there was none. `runs` are MeetingStepRun-like
    objects with step, started_at and ended_at, oldest first."""
    if not runs:
        return None
    before = None
    for run in runs:
        if run.started_at <= instant and (run.ended_at is None or instant < run.ended_at):
            return run.step
        if run.started_at <= instant:
            before = run.step
    return before if before is not None else runs[0].step


def split_by_step(
    transcript: Transcript, recording_start: datetime, runs: Sequence
) -> dict[int, list[str]]:
    """Group a timestamped transcript's lines by meeting step (steps in order)."""
    grouped: dict[int, list[str]] = {}
    for line in transcript.lines:
        step = step_at(recording_start + timedelta(seconds=line.at or 0), runs)
        if step is None:
            step = 0
        grouped.setdefault(step, []).append(line.text)
    return dict(sorted(grouped.items()))
