# Future Enhancements

Backlog of features and improvements identified while building the app.
Check items off as they're implemented; add new ones as they come up.
When picking up new work, skim this file first — mark anything that's
already done, and consider suggesting the next item if nothing else is
queued.

## Authorization & Access Control

- [ ] Refresh tokens / session revocation. Access tokens are long-lived (24h)
      bearer JWTs. Changing a password ends that person's sessions, but logging
      out doesn't invalidate a copied token.
- [ ] Keep set-password links (and calendar feed secrets) out of the app's
      access log: the token is part of the address, so uvicorn records it.
- [ ] Email addresses differ by case in places: the web login and
      forgot-password ignore case, the API login doesn't, and the database
      allows two accounts that differ only by case. Store them lower-cased.
- [ ] Team admins in the JSON API. The web UI lets a member flagged
      `team_memberships.is_team_admin` do admin-level work on that one team
      (rocks, issues, to-dos, scorecards, meetings, the team's roster, new
      accounts on it). The API (app/api/crud_router.py, routes.py,
      users_router.py, vto_router.py) still treats those writes as org
      Admin only and doesn't know about team admins. Teach `write_roles` /
      `edit_roles` and app/api/scoping.py a per-team check if the API is
      ever used for real writes.
- [ ] Email on JSON API writes. The web UI emails a new To-Do or Rock owner
      (app/core/assignment_emails.py), but creating/updating them through the
      JSON API (app/api/crud_router.py) does not. Add the same hooks if the API
      is ever used for real writes.
- [ ] Long-term audit trail. The Activity log (app/core/activity.py) now
      records every add/edit/delete with who + when, including role changes
      and deletes - but it's pruned after ACTIVITY_RETENTION_DAYS (90) and
      every role can read it. If churches need a compliance-grade audit
      record, keep a separate admin-only, non-pruned copy (or export).
- [ ] Content-Security-Policy header. Not set yet - the templates rely on
      inline htmx `hx-on::` attributes and two inline scripts in base.html
      (CSRF header injection, and the pre-paint theme snippet that has to
      run before first paint to avoid a flash of the wrong theme), so a CSP
      tight enough to matter would need those moved to external JS first
      (the theme snippet would need a nonce or hash, since it must stay
      inline).
- [ ] Login rate limiting is IP-keyed only (10 failed attempts / 15 min,
      see app/core/rate_limit.py). Blunts single-source brute force, but
      an attacker spraying many accounts from many IPs isn't slowed down,
      and a NAT'd network (e.g. a whole school building) shares one bucket.
      Consider adding a per-account counter alongside the per-IP one if
      targeted-account attacks turn out to be the bigger risk in practice.
      Also in-memory/per-process - fine for a single on-prem instance, not
      distributed-safe if this ever runs multi-worker/multi-instance.

## Data Model

- [ ] Teams: a church-wide view. Everything is per team now (each with
      its own VTO, rocks, scorecards, ...); there's no org-level VTO or
      roll-up report across teams. EOS usually has a company-level VTO that
      department teams' VTOs hang off - consider one that isn't tied to a
      team (admin-edited, readable by all), or a cross-team dashboard.
- [ ] Activity feed + teams: "last seen" is one timestamp per person, so
      opening the feed on one team marks every team's entries as read.
      Entries with no team (user/org changes, plus anything logged before
      teams existed whose record has since been deleted) are shown to admins
      under "All teams" only - so a team admin never sees the "user created"
      entries for accounts they added to their team. A per-team "last seen" would need a small table.
- [ ] JSON API scoping is by org/team only. The web UI is stricter in a few
      ways the API doesn't enforce: an owner/occupant must be a *member* of
      the row's team (the API only checks they're in the org); a seat's
      parent must be on the same team; a measurable's owner must be on its
      scorecard's team; a to-do's related issue must be on the to-do's team.
      Share one validation layer if the API is ever used for real writes.
- [ ] Rocks and To-Dos keep their owner when that person is removed from the
      team (they must have an owner, unlike a seat or a scorecard row, which
      are vacated/unowned). Consider letting them be unowned, or prompting to
      reassign.
- [ ] The accountability chart is per team: a seat can only report to a seat
      on its own team, and one whose parent is elsewhere (older data) shows
      at the top of its team's chart. EOS usually hangs department seats off
      Leadership Team seats - add an org-wide "whole chart" view (e.g. under
      All teams) that links seats across teams.
- [ ] Home team (users.team_id) has no UI of its own: it's the first team
      ticked when a user is created, and moves to another of their teams if
      they're removed from it. It only decides which team a non-admin lands
      on before they've picked one. Either add a "home team" picker or drop
      the column once nothing else reads it.
- [ ] People Analyzer: core values ratings are currently a simple boolean
      per value. Real GWC/People Analyzer practice often uses a 3-state
      rating (+ / +- / -). Consider widening `core_values_ratings` if the
      simple boolean turns out to be too coarse in practice.
- [ ] VTO versioning/history. Each team's VTO is currently a single
      current-state row (upsert in place). EOS orgs revisit their VTO periodically
      (quarterly/annually) — consider keeping prior versions instead of
      overwriting.
- [ ] Live-meeting follow-ups: step lengths are fixed in
      app/core/meeting_session.py (make them per-team settings); only admins
      (and that team's team admins) see the steps - members/viewers could get a read-only live view of the
      current step; a Meetings-page report of step times over several
      meetings (which step runs over, and by how much).
- [ ] Recurring meetings. Meetings are scheduled one at a time; a weekly
      team meeting has to be scheduled each week. Add "repeat weekly" (and
      the calendar RRULE for it) if teams want it, plus a way to change or
      cancel one occurrence versus the series.
- [ ] Email on JSON API meeting writes. Scheduling, changing or cancelling a
      meeting through the JSON API (app/api/crud_router.py) does not send
      invitations or bump the calendar sequence; only the web UI does.
- [ ] Emails that failed are not sent again later. A send is retried a couple
      of times straight away (app/core/email.py), and a failure is recorded
      (Settings > Email problems), but nothing re-sends it afterwards - so a
      long mail-server outage loses that day's emails, including a weekly
      summary. Store enough on notification_log (or a queue table) to retry
      failed rows with backoff for a day or so.
- [ ] One-click unsubscribe (RFC 8058). Optional emails carry a
      `List-Unsubscribe` link to My notifications, which needs a login. A
      signed per-email token and a `List-Unsubscribe-Post` endpoint would let
      mail programs unsubscribe someone in one click without signing in.
- [ ] Check the emails in real mail programs. The tests prove they render,
      load nothing from outside and read fine as plain text, but nobody has
      looked at them in Outlook, Gmail or a phone. `python -m scripts.preview_emails
      --send you@church.org` sends one of each.
- [ ] Seat vacancy reporting — a quick endpoint/view listing seats with no
      current `user_id`, useful for accountability-chart gap analysis.
- [ ] Google/Microsoft calendar integration (planned for later). Should be
      an optional sync layer bolted onto Meeting (external event ID +
      push/pull), not baked into the core domain model — consistent with
      the on-prem/no-required-external-deps rule in CLAUDE.md. Meetings now
      have a real start time, length, location and a stable calendar UID
      (`ical_uid`, `ical_sequence`), and invitations/subscription feeds
      already work through .ics files, so this would only add two-way sync.
- [ ] Notes on Rocks/Issues/To-Dos are a single free-text field with no
      author, timestamp, or history (last save wins, and two people editing
      at once overwrite each other). If teams want a running log, make it
      a note/comment table (who + when) instead of one column. Also: notes
      are readable by every role in the org, including viewers.

- [ ] Rock milestones follow-ups: (1) email/notify a Rock's owner as a
      milestone's due date approaches (overdue ones are flagged on the Rocks page
      and in the weekly digest); (2) drag-to-reorder (today
      they keep the order typed, and the edit form can't move one); (3) carry a
      Rock's unfinished milestones over when it rolls into the next quarter;
      (4) the JSON API (app/schemas/rock.py, crud_router.py) doesn't know about
      milestones - expose them read-only, or add a tick endpoint; (5) show who
      ticked a milestone and when (stored in `completed_by_id` / `completed_at`,
      but only the Activity log shows it); (6) an email when a Rock's last
      milestone is ticked and it's marked done.

## Web UI

Done - all nine EOS tools have a page: Rocks, Issues, To-Dos, Teams,
Users, Scorecards, Meetings, Seats/Accountability Chart, VTO, People
Analyzer. Nothing left on the original page list; next UI work is
whatever the app actually needs in practice (polish, new workflows)
rather than filling a gap.


- [ ] Scorecards follow-ups: (1) edit a scorecard's name / start date
      after creation (today a wrong start date means delete + recreate);
      (2) reorder measurables (rows follow the order they were added);
      (3) a Reports page with trend charts built from scorecard data (the
      old sparklines were removed on purpose); (4) moving a scorecard to
      another team (today: copy it into the other team, then delete it);
      (5) the REST API's scorecard-entry
      endpoints are admin-only, so owners can't use them to bypass the
      "owner or admin" rule the web UI enforces - revisit if API access
      for owners is ever needed.

- [ ] Activity log follow-ups: filter the feed by type (Rocks, Issues, ...)
      or person; a "For you" view of changes to things you own or were
      assigned (closer to how Teams' Activity works); and show the unread
      indicator on the mobile hamburger button too, since the sidebar
      badge is hidden while the menu is collapsed.


## Ops / Dev Experience

Done: Dockerfile + docker-compose now run the whole app (not just
Postgres), with migrations applied automatically on container start.

- [ ] Automated test suite (pytest). `tests/` has unit tests for the
      current-team rules plus DB-backed route and API tests (access control
      across teams and orgs) that run against a throwaway Postgres database,
      in CI too. Still missing: tests for the other pages' behaviour
      (scorecard maths, notes, activity feed...), migration tests, and
      browser tests - the dropdown-narrowing JS (base.html) is only checked
      by hand.
- [ ] CI pipeline: `.github/workflows/deploy.yml` now runs ruff (E9/F
      only), pytest and a Docker build on every push/PR, and auto-deploys
      `main` to the droplet over SSH. Still missing: type-check (mypy).
- [ ] Turn backups on for the live server (built, then deliberately left off
      on 2026-12-08). Add the `backup` profile (docs/BACKUPS.md) and set up an
      off-server copy. Before relying on deploy/pull-backups.ps1, fix it: it
      opens an SSH connection per step, which `ufw limit` blocks. An untested
      fix is in `git stash`.
- [ ] Backup follow-ups: show a missed or failed backup inside the app (or
      email admins) instead of only `docker compose ps`; encrypt backup files.
- [ ] HTTPS with a church's own certificate. The optional Caddy proxy
      (docs/HTTPS.md) gets public certificates, which an air-gapped site
      can't. Document or add settings for supplying certificate files.
- [ ] The `db` service's Postgres credentials (docker-compose.yml) and
      SECRET_KEY's dev-only fallback are safe-for-testing defaults, not
      production-safe. Copy .env.example to .env and set real values
      before this runs anywhere that matters.

## UI

- [ ] Replace the browser's native `confirm()` prompts (`hx-confirm` on the
      delete / remove / resend buttons) with a styled in-app confirmation, so
      they match the drawers and read well on phones.

## UI

- [ ] Show `team_badge` in the activity feed entries (ActivityLog only has a
      team_id, so it needs the team loaded) and in the user hover card
      (avatar.js builds that card as plain text). Native <select> dropdowns
      (team switcher, team pickers) can't render badges; a custom picker
      would be needed.

## UI

- [ ] Collision ring for avatars/team badges. When a team or person's colour
      matches a visible neighbour (only possible once all 20 palette colours are
      in use nearby), add a 2px ring (#FFFFFF on dark, #1A1A1A on light
      backgrounds) instead of recolouring.

## Dashboard

Done (phase 1): role-aware widgets with no AI (app/core/dashboard.py): My week,
team health, a needs-attention panel per team a person administers, and an admin
roll-up under All teams.

- [ ] Dashboard briefing follow-ups. Done (phase 2): on-demand, kept for the day per person
      and view, for every role, hidden without a key, counted in the monthly budget. Still
      open: share one team-level briefing between people with identical access (today each
      person pays for their own); pre-generate overnight in the worker if people want it
      waiting; let the briefing use the chat's lookup tools for deeper questions (notes,
      trends) once phase 3 needs them.
- [ ] Meeting prep follow-ups. Done (phase 3): per-team prep for team admins, and recent issue
      titles in the overview so it can name themes; notes now go with their items; an admin on
      All teams gets a collapsible section per team. Still open: let members see a prep without
      people's names; last meeting's to-dos once the app records them; the Meetings page could offer the prep
      beside the meeting; themes across rocks and to-do titles too.
- [ ] Ops strip follow-ups. Done (phase 4): admin strip on Dashboard > All teams (AI tokens vs
      the monthly limit, by kind, last month; email sent/failed). Still open: a spend estimate
      in dollars (needs a price setting); warn admins by email when use passes 80%; show
      backups and disk space once backups are on; per-person AI use if the church wants it.
- [ ] Dashboard widgets could link the per-person overdue counts to a To-Dos filter
      that the page already honours (`?owner=`); add the same for measurables.

## Chat assistant (see PLAN-CHAT.md)

- [ ] Emails that link to the specific item. Every email links to a list page
      (`/rocks`, `/todos`, ...). Now that lists accept `?focus=<id>`
      (app/core/links.py `entity_url`), the assignment, off-track and reminder
      emails can link straight to the rock, to-do or issue.
- [ ] Deep-link gaps: `?focus=` opens the right team and highlights a row, but
      it doesn't open that row's notes drawer, and list filters are
      one-request-only (not remembered). Add a "Filter" control on the list pages
      so people can build the same filters by hand, not only via links.
- [ ] Chat later: write actions with a confirmation card; meaning-based search of
      notes (pgvector in the existing Postgres, swap the image for
      `pgvector/pgvector:pg16`); saved or scheduled questions.
- [ ] Schema drift: `alembic revision --autogenerate` wants to drop the index
      `ix_team_memberships_team_id` (a migration created it, the model doesn't declare
      it). Either add `index=True` to `TeamMembership.team_id` or drop the index in a
      migration. Found while adding the chat tables; left alone there.
- [ ] Chat: the browser test does not cover the Stop button mid-answer, the "not
      configured" state, or a `navigate` link that jumps to the page by itself.
- [ ] Meeting recap follow-ups (all three AI phases shipped, see PLAN-MEETING-AI.md). Ideas:
      suggest milestones for a new rock; let a suggested to-do link to an issue; undo a
      dismissed suggestion; a button to copy the AI's decisions into the
      meeting's "Decisions and notes"; include the AI summary in the recap email; a
      "Missed the meeting?" card on the Dashboard for the newest recap you haven't read; a
      chat tool that searches recaps; read a Word/PDF transcript; show who spoke when the
      transcript names speakers.

- [ ] Meeting recorder follow-ups (phase 1 shipped, see PLAN-MEETING-TRANSCRIBE.md): record from the
      meeting rail itself without a second tab; silence-aware segment cuts with a little overlap; keep
      unsent audio across a reload (IndexedDB); microphone picker; vocabulary hints (team member names)
      to the speech-to-text service if the church agrees; a higher-resolution app icon.
