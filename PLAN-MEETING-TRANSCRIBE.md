# Plan: record a meeting in the browser and feed it to the AI recap

Status: **phase 1 done** (not yet tried with a real microphone and key: see "First live test").

## Decisions confirmed

- Browser recorder first (no native app), installable as a PWA, plus a recorder page
  meant for a phone placed on the table (it works on a laptop in a second tab too).
- **No speaker identification.** The host assigns owners when accepting suggestions.
- A **hosted speech-to-text (STT) vendor** is acceptable for accuracy. First vendor:
  OpenAI (`gpt-4o-transcribe`), behind `app/core/stt.py` so it can be swapped.
- The AI recap flow stays as it is: preview, explicit confirm, send once, keep only
  the recap and suggestions.

## How it works

1. The host starts the meeting as usual, then opens **Recorder** (link in the meeting
   panel, or the PWA shortcut) on the laptop or a phone. Only admins of the team that
   is running the meeting can use it.
2. `app/static/recorder.js` records the microphone in segments of about 45 seconds
   (each segment is a complete audio file) and `POST`s each one to
   `/meetings/session/audio`. Silent segments are not uploaded.
3. The server checks the person and the running meeting, forwards the audio to the STT
   vendor from memory, and returns the text. **Neither audio nor text is written to the
   database, disk or log.**
4. The text accumulates **in the recording device's browser** (localStorage, keyed by
   meeting), with times measured from the meeting's start, as `[H:MM:SS] text` lines,
   a format `app/core/transcript.py` already reads. So the existing step alignment works
   with no "recording started at" nudging.
5. After the meeting is finished, **Send to recap** posts that text to
   `POST /meetings/{id}/recap/recorded`, which shows the normal preview page. The host
   confirms, and the existing recap run happens. The browser copy is then cleared.

## Why the text lives in the browser, not the server

CLAUDE.md promises the app never stores a transcript. Keeping the running text on the
recording device keeps that true with no new table and no audio files to clean up. The
cost: if the device is wiped before hand-off, the text is gone. Audio segments that fail
to upload stay in memory for retry; a closed tab loses them.

## Privacy checklist

- [x] CLAUDE.md: new approved outbound path (meeting audio to the STT vendor while a
      host is recording; not stored).
- [x] Visible "recording" state, and a note telling the host to tell the room.
- [x] Not offered without `OPENAI_API_KEY`; the app and CI work without it.
- [x] Test: audio and transcript text appear in no table and no log.
- [x] The vendor is sent only audio, a language hint and a generic prompt: no names,
      no church data.

## Phases

1. **(this change)** STT module, audio endpoint, recorder page + JS, hand-off to the
   recap preview, PWA manifest and service worker, tests, docs.
2. Rail control so a laptop host can record without a second tab (htmx swaps the rail,
   so the recorder state must survive them).
3. Better capture: per-segment overlap or silence-aware cuts, a retry queue that
   survives a reload (IndexedDB for unsent audio), an input-device picker.
4. Optional: vocabulary hints (team member names) to the STT vendor, if the church agrees
   to send them.

## First live test (do this before relying on it)

The server side and the hand-off are covered by tests with a scripted vendor. The browser
recorder (`app/static/recorder.js`) needs a real microphone, so it has only been syntax-checked.
1. Put `OPENAI_API_KEY=...` in `.env` on the droplet (and a spend limit in OpenAI's dashboard),
   `docker compose up -d --build`.
2. Start a meeting, open Record audio on a phone (HTTPS, microphone allowed), talk for 2 minutes.
   Words should appear within about a minute of each 45-second piece.
3. Finish the meeting, press Send to the recap, check the preview lines up with the steps.
4. Check iPhone Safari (records `audio/mp4`) and Android Chrome (`audio/webm`).

## Known limits

- Icons for the installed app are the 180px touch icon scaled up; supply a larger logo for a crisp one.
- A closed tab loses audio that had not yet been turned into text. Text already heard is kept
  in the browser for a week or until discarded.
- Segments are cut every 45 seconds regardless of speech, so a word on the boundary can be lost
  or split. Phase 3 addresses this.
