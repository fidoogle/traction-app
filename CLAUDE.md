# Traction/EOS App for Southwest Baptist Church

## What this is

A Python application implementing the Traction/EOS (Entrepreneurial Operating
System) business process, adapted for church ministry administration
(rocks/goals, scorecards, L10 meetings, issues lists, org-chart/accountability
charts, etc.).

## Deployment constraints

This app was first designed to run on a church's own infrastructure. For the
current client that is **no longer required**: it runs on a DigitalOcean
droplet, and calling a hosted service (the Anthropic API, for the chat
feature) is allowed. The rest of the original posture still holds unless a
task says otherwise:

- **Docker-first deployment.** Ship as Docker images / docker-compose, not as
  a "run pip install and hope" app.
- **Core features must not depend on an outside service.** Rocks, scorecards,
  meetings, issues, to-dos and login all work with no internet. Chat is the
  exception: it is always on, and with no `ANTHROPIC_API_KEY` set it shows a
  "not configured" message instead of failing. The app must still boot, and CI
  must still pass, without a key.
- **Data stays local, except what chat sends.** Church data (personnel,
  meeting notes, goals, scorecards) is sensitive. No telemetry, analytics
  beacons, or other outbound calls that transmit church data. The only
  approved outbound path is the chat feature's calls to the Anthropic API,
  which send the user's question and the records its read-only tools return; the
  Dashboard briefing (only when a user asks for it), which sends the figures and titles
  that person's Dashboard already shows; and the meeting recap (only when an admin of
  the team uploads a transcript and confirms the preview), which sends that transcript
  once, with the team's name, its members' names, and the titles and short notes of its
  open issues, to-dos and this quarter's rocks (so it can suggest what to add or close),
  and **never stores the transcript**: only the recap and suggestions the AI writes are
  kept, and nothing changes until a team admin accepts a suggestion
  (app/core/meeting_recap.py, app/web/meeting_actions.py); and the meeting recorder
  (only while an admin of the team is running a meeting and presses Record, and only
  when an `OPENAI_API_KEY` is set), which sends short pieces of meeting audio to a
  speech-to-text service with a generic hint and no names or church data, and
  **never stores the audio or the text** on the server: the words stay in the
  recording device's browser until the admin hands them to the recap preview
  (app/core/stt.py, app/static/recorder.js).
  People Analyzer data and personnel notes are never sent. See PLAN-CHAT.md,
  PLAN-MEETING-AI.md and PLAN-MEETING-TRANSCRIBE.md.

## Stack

- **Backend:** Python, FastAPI
- **ORM:** SQLAlchemy
- **Database:** PostgreSQL (runs as its own container; no managed/cloud DB
  service assumed)

## Implications for how to build things

- Prefer libraries that work offline / vendor their own assets (no
  CDN-loaded JS/CSS/fonts in server-rendered or bundled frontend code).
- Config should default to sane values that boot with nothing external
  (local Postgres via docker-compose service name, no SMTP/OAuth/API key
  required to start).
- Auth should support a self-contained local mode (e.g. local
  username/password) — don't make an external IdP mandatory.
- Migrations via Alembic (SQLAlchemy's standard companion) should be part of
  the deployment story, not manual schema edits.
- When adding a new dependency, check whether it phones home or requires an
  internet connection at runtime; avoid it or make it optional if so.
- Chat (see PLAN-CHAT.md): tools are read-only and must reuse the same team
  scoping as the web UI (app/core/team_access.py); never expose People
  Analyzer data or personnel notes; a user only ever sees their own threads.

## Workflow

- Commit completed, tested, and verified work sooner rather than later.
  Prefer piecewise commits over batching up a large set of changes — once a
  unit of work is done and verified, commit it before moving on to the next.
- When work surfaces a feature or improvement worth doing but out of scope
  for the current task, add it to `TODO-ENHANCEMENTS.md` instead of letting
  it drop.
- Before starting new work, skim `TODO-ENHANCEMENTS.md`: check off (remove)
  any items that have already been implemented, and consider whether an
  existing item fits naturally alongside the current task — if so, suggest
  tackling it together.
