"""Reading uploaded transcripts and lining them up with the meeting's steps (no database)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.core import transcript as tx

T0 = datetime(2026, 10, 12, 15, 0, 0, tzinfo=timezone.utc)


def times(parsed):
    return [(line.at, line.text) for line in parsed.lines]


def test_webvtt_cues_lose_their_markup_and_keep_their_times():
    vtt = "WEBVTT\n\n1\n00:00:01.000 --> 00:00:04.000\n<v Dave>Welcome everyone.</v>\n\nNOTE a comment\n\n" \
          "00:01:05.500 --> 00:01:09.000\nLet's start\nwith rocks.\n"
    parsed = tx.parse(vtt)
    assert parsed.fmt == "WebVTT" and parsed.timestamped
    assert times(parsed) == [(1.0, "Welcome everyone."), (65.5, "Let's start with rocks.")]
    assert parsed.duration == 65.5


def test_srt_with_an_hour_mark():
    srt = "1\n00:00:01,000 --> 00:00:04,000\nHello there\n\n2\n01:00:00,000 --> 01:00:03,000\nOne hour in\n"
    parsed = tx.parse(srt)
    assert parsed.fmt == "SRT" and times(parsed)[-1] == (3600.0, "One hour in")


def test_plain_text_with_leading_times():
    parsed = tx.parse("[00:00:05] Welcome\n[00:05:30] Next, rocks\n12:10 scorecard time\nmore on that\n")
    assert parsed.timestamped and parsed.fmt == "text with times"
    # "12:10" is minutes:seconds; a line with no time carries the one before it.
    assert times(parsed) == [(5, "Welcome"), (330, "Next, rocks"), (730, "scorecard time"), (730, "more on that")]


def test_otter_style_speaker_headers():
    parsed = tx.parse("Dave Smith   0:05\nWelcome all.\nMary   5:30\nRocks are on track.\nDave Smith   12:00\nOk.\n")
    assert parsed.timestamped
    assert (330, "Rocks are on track.") in times(parsed) and (720, "Dave Smith:") in times(parsed)


def test_text_without_times_is_still_accepted_and_clock_times_are_not_mistaken_for_them():
    parsed = tx.parse("We met at 9:05 AM today.\nSome talk\n10:30 AM service\nmore\n")
    assert not parsed.timestamped and parsed.duration is None
    assert [line.text for line in parsed.lines][0] == "We met at 9:05 AM today."


def test_a_stray_time_in_untimed_text_does_not_turn_it_into_a_timed_transcript():
    assert not tx.parse("Talk about the 10:30 service\n10:30 is too early\nok\n").timestamped


@pytest.mark.parametrize("bad", ["", "   \n ", b"\x00\x01\x02"])
def test_empty_or_binary_uploads_are_refused(bad):
    with pytest.raises(tx.TranscriptError):
        tx.parse(bad)


def test_size_limits():
    with pytest.raises(tx.TranscriptError, match="too large"):
        tx.parse(b"a" * (tx.MAX_BYTES + 1))
    with pytest.raises(tx.TranscriptError, match="too long"):
        tx.parse("word " * (tx.MAX_CHARS // 5 + 10))


def test_windows_text_encodings_and_byte_order_marks_are_read():
    assert tx.parse("﻿café time".encode("utf-8")).lines[0].text.endswith("café time")
    assert tx.parse("café time".encode("cp1252")).lines[0].text.endswith("café time")


def run(step, start, end):
    return SimpleNamespace(step=step, started_at=T0 + timedelta(seconds=start),
                           ended_at=None if end is None else T0 + timedelta(seconds=end))


RUNS = [run(0, 0, 300), run(1, 300, 420), run(1, 450, 600)]


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def test_a_moment_belongs_to_the_step_whose_clock_was_running():
    assert tx.step_at(at(10), RUNS) == 0
    assert tx.step_at(at(300), RUNS) == 1       # the boundary belongs to the step that began
    assert tx.step_at(at(500), RUNS) == 1


def test_a_moment_in_a_pause_or_outside_the_meeting_goes_to_the_nearest_earlier_step():
    assert tx.step_at(at(430), RUNS) == 1       # paused between two Rocks runs
    assert tx.step_at(at(9999), RUNS) == 1      # after the last run
    assert tx.step_at(at(-60), RUNS) == 0       # before the clock started
    assert tx.step_at(at(5), []) is None


def test_split_by_step_uses_the_offset_of_the_recording():
    parsed = tx.parse("[0:00:10] a\n[0:04:00] b\n[0:05:30] c\n[0:09:00] d\n")
    assert tx.split_by_step(parsed, T0, RUNS) == {0: ["a", "b"], 1: ["c", "d"]}
    # A recording that began two minutes after the meeting clock puts every line two minutes later.
    assert tx.split_by_step(parsed, T0 + timedelta(seconds=120), RUNS) == {0: ["a"], 1: ["b", "c", "d"]}
    # One that began a minute earlier puts them a minute earlier.
    assert tx.split_by_step(parsed, T0 - timedelta(seconds=60), RUNS) == {0: ["a", "b", "c"], 1: ["d"]}
