# Plan: AI recap of a meeting from an uploaded transcript

Status: **phases 0-3 done.**

## Decisions confirmed

- Meetings are in person, in a room. The church records and transcribes with a
  **third-party service, outside this app**. This app never records or transcribes
  audio (no microphone code, no speech-to-text, no audio storage).
- The host **uploads or pastes the transcript** after the meeting. The app does not
  store it: it is used for one AI run and then discarded. Archiving transcripts is
  done elsewhere. Only the AI's output (summary, decisions, action-item proposals)
  is kept.
- The whole team can see the archived recap (summary, decisions, action items).
- Sending the transcript to the Anthropic API is an approved outbound path (a third,
  beside chat and the Dashboard briefing). CLAUDE.md must be updated when phase 2
  ships.
- The AI never writes data itself. It proposes; a person accepts.

## Phase 0 - Start confirmation modal (DONE)

Both Start buttons (nav play button, Meetings-page "+") open a modal first:
team name, "the timer starts immediately", which scheduled meeting it will be
recorded as (or that it will be unscheduled), a link to schedule instead, who can
run it. `GET /meetings/session/start-confirm`; the real start is unchanged.

## Phase 1 - Step runs and a recap page (no AI) (DONE)

Needed so transcript text can later be tied to meeting steps, and useful by itself.

- New table `meeting_step_runs` `(meeting_id, step, started_at, ended_at)`: one row per
  stretch a step's clock ran (a pause closes it, a restart opens a new one).
  `meeting_session.py` opens a run wherever a clock starts and closes it in `_bank`.
  Existing `step_seconds` bookkeeping stays as it is. (Chosen over a raw event log:
  same information, and mapping a transcript time to a step is a plain interval lookup.)
- Recap page `/meetings/{id}/recap` for a completed meeting, visible to the team
  (same scoping as other team pages): time used per step vs allotted, and a
  decisions/notes field the host can fill in (also closes the existing TODO item
  about meeting decisions/notes). Linked from the Meetings page row and the recap email.

## Phase 2 - Upload a transcript, get a summary (DONE)

- On the recap page (admins of the team, after the meeting is finished): upload
  .txt / .vtt / .srt or paste text. Size cap (about 1 MB). Parse timestamps when present.
- **Mapping to steps.** If the transcript has timestamps, ask "transcript starts at"
  (default: the meeting's `started_at`; the host can nudge it) and place each line in
  the step interval from `meeting_step_runs`. With no timestamps, the model
  assigns topics to steps from content and the result is marked "approximate".
- The host sees a preview (length, detected format, step alignment) and confirms before
  anything is sent. A short notice says the text goes to Anthropic and is not kept.
- One structured-output call (model `claude-sonnet-5-5`, usage logged in `ai_usage`
  like the briefing) returns: overall summary, a summary per step, decisions.
- Stored in `meeting_summaries` (meeting_id, per-step JSON, decisions, model,
  generated_at, generated_by). **No transcript column. The upload is not written to
  disk or the database, not logged, and not included in error reports.** Regenerating
  needs a re-upload.
- Hosts can edit the stored summary. Re-upload replaces it.
- Treat the transcript as untrusted text (prompt-injection safe: no tools in this call,
  output validated against a schema).

## Phase 3 - Action-item and close-out proposals (DONE)

- Same call (or a second one) is also given the team's open rocks, issues and to-dos
  (the briefing already builds this context; item notes are allowed, People Analyzer
  and personnel notes never) and returns proposals: new rock / issue / to-do,
  close an issue or to-do, rock status change. Each has an evidence quote and its step.
  Existing items are matched first so nothing is proposed twice.
- `meeting_proposals` table: kind, payload, target record, evidence, step, status
  (pending / accepted / dismissed), url of the resulting record.
- Review cards on the recap page: Create (opens the normal create drawer prefilled, or
  one-click accept) / Mark done (links to the record) / Dismiss. Accepting runs as the
  acting user with the normal team-permission checks.

## Later

- Chat tool `search_meeting_recaps` (summaries only) so people can ask "what did we
  decide about X?"
- "Missed the meeting?" card on the Dashboard for the newest unread recap.
- Per-team step lengths and a step-time report across meetings (already in TODO-ENHANCEMENTS.md).
- If the church ever wants in-app recording: local Whisper in a worker container, so audio
  never leaves the server. Not planned now.

## Privacy checklist for phase 2 (all done)

- [x] CLAUDE.md "approved outbound path" list updated: meeting transcript uploaded by an
      admin, sent once, not stored.
- [x] Confirmation text before the transcript is sent (the preview step, plus a browser confirm).
- [x] Transcript never persisted or logged; a test scans every table and the log for it.
- [x] Works with no `ANTHROPIC_API_KEY` (the upload is not offered), CI passes without a key.

## How phase 2 works (for whoever touches it next)

- `app/core/transcript.py`: parses .vtt / .srt / text with times / Otter-style / plain text,
  and maps lines to steps with `meeting_step_runs` (a pause or time outside the meeting goes
  to the nearest earlier step). Limits: 1 MB, 400,000 characters.
- `app/core/meeting_recap.py`: one `messages.create` call with a single forced tool
  (`record_recap`), no other tools, no church data besides team name, date and step names.
  The output is validated (steps 0-5, lengths capped, junk dropped) and shown only as text.
  Tokens go to `ai_usage` as kind `recap`, and the hourly/monthly chat limits apply.
- Routes (admins of the team, finished meetings only): `POST /meetings/{id}/recap/preview`
  (reads the file; nothing sent), `POST .../generate` (the preview form posts the text back
  to the server; sent to the AI once), `GET/POST .../recap/ai` (edit), `POST .../recap/ai/delete`.
- Table `meeting_summaries` (one per meeting; replaced by a new upload; cascades with the meeting).
  There is no transcript column anywhere.

## How phase 3 works

- The same recap call also receives this team's open issues, to-dos and this quarter's
  rocks (title, owner, short notes, each with a ref like `i1`/`t1`/`k1`) and the members'
  names, and returns `proposals`: new_todo / new_issue / new_rock / close_issue / close_todo /
  rock_status. `validate_proposals` keeps only well-formed ones that point at a ref we issued
  (of the right kind), drops new items that repeat an open title, and resolves owners only by
  an unambiguous name on the team. Each has a one-sentence `reason` in the model's own words
  (it is told not to quote the transcript, which is never stored).
- Saved as `meeting_proposals` (migration e5a9c3b7d1f2). Nothing changes until a team admin
  clicks: `app/web/meeting_actions.py` does what the Rocks/Issues/To-Dos pages do (same checks,
  activity log, assignment and off-track emails). A record that changed since is not touched
  and the suggestion is dismissed.
- Recap page: admins get cards to Create / Close / Change status / Dismiss (fields editable);
  everyone on the team sees what was accepted as the meeting's action items. A new recap
  replaces open suggestions but keeps accepted ones.
