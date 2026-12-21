# Chat assistant

A panel (top-bar chat button) where people ask questions about their teams' data in plain
language. It looks things up with read-only tools and links to the pages. It cannot
change anything. Design and decisions: `PLAN-CHAT.md`.

## What leaves the server

Each question, and the records the lookups return, are sent to Anthropic's API. Nothing
else is sent. People Analyzer data and personnel notes are never sent: no tool reads them.
Each person sees only their own conversations. Tools show only what that person could
open in the app (same team rules as the web pages).

## Dashboard briefing

The Dashboard has a "Briefing" card: a few AI-written lines on where things stand. It is
written only when someone clicks "Write my briefing", then kept for the rest of the day
(Refresh works after 10 minutes). An admin looking at "All teams" also sees one collapsible
section per team (open where something needs attention), each with its own meeting prep. It uses the same API key and the monthly budget, and is
hidden when no key is set.

What is sent: the figures and item titles the Dashboard already shows that person, plus the
titles of open issues on the teams on screen. So a viewer's briefing holds team totals only,
a member's adds their own items, a team admin's adds the people on the teams they administer,
and only an admin looking at "All teams" gets the church-wide roll-up (people with the most
overdue work, teams with no meeting). An item's notes go with it (cut to 800
characters), since they describe or clarify that item. People Analyzer data is never sent. Each briefing belongs to one person and one view; nobody else sees it.
Old ones are deleted by the worker after 7 days. Code: `app/core/briefing.py`.

The briefing also gets the titles, status and short notes of issues raised on the teams on
screen in the last 90 days, so it can point out themes that keep coming back.

**Meeting prep.** On each team a person administers, the "needs your attention" card has a
"Prepare my meeting" button. It writes a short brief for that one team: what to celebrate,
scorecard misses (with streaks) and gaps, off-track rocks and overdue milestones, overdue
to-dos by owner, and which open issues to take first. Only that team's data (notes included) is sent, only
team admins (and admins) can ask, and it is kept for the day for the person who asked.

## Turning it on

1. In the Anthropic Console create an API key (its own workspace) and set a monthly spend
   limit.
2. On the droplet, add to `/opt/traction-app/.env` (it is git-ignored and survives deploys):
   `ANTHROPIC_API_KEY=sk-ant-...`, then `chmod 600 .env`.
3. `docker compose up -d` (the key goes to the `app` container only, not the worker).
4. Confirm the droplet can reach the API (outbound TCP 443 must be allowed, including any
   DigitalOcean Cloud Firewall):
   `docker compose exec app python -c "import urllib.request as u; print(u.urlopen('https://api.anthropic.com').status)"`
   Any HTTP response, even an error code, proves the connection works.
5. If you use the bundled Caddy (`docs/HTTPS.md`), `deploy/Caddyfile` already sets
   `flush_interval -1` so answers stream. Restart it after pulling:
   `docker compose up -d caddy`. Any other proxy or load balancer must not buffer
   responses (the app sends `X-Accel-Buffering: no`) and needs an idle timeout over 60 s.

With no key the app runs normally and the panel says it is not set up.

To switch to the church's own account: create their Console account, make a key, replace
`ANTHROPIC_API_KEY` in `.env`, `docker compose up -d`, and revoke the old key.

## Settings (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | empty | Blank means "not configured" |
| `CHAT_MODEL` | `claude-sonnet-5-5` | Model used |
| `CHAT_EFFORT` | `medium` | `low` is cheaper and faster, `high` thinks longer |
| `CHAT_RETENTION_DAYS` | `90` | The worker deletes threads untouched this long, daily. `0` keeps all |
| `CHAT_MAX_MESSAGES_PER_USER_PER_HOUR` | `60` | Per-person limit |
| `CHAT_MONTHLY_TOKEN_BUDGET` | `0` | Organization-wide cap per month. `0` means none |

## Watching it

- Admins see a "How the app is running" card on the Dashboard under All teams: tokens used
  this month against `CHAT_MONTHLY_TOKEN_BUDGET` (turns to a warning at 80%), split into chat,
  briefings and meeting prep, last month's total, and how many emails failed. Token counts are
  kept in their own table (`ai_usage`, one row per call, counts only, kept 400 days), so
  deleting old chats doesn't lower the total.

- `docker compose logs app | grep "chat step"` shows each model call with the user, model
  and token counts (including cache reads).
- Spend is in the Anthropic Console.
- Errors shown to people are generic; details are in the app log.

## Before relying on it

- Tell the client that questions and returned records go to Anthropic, and confirm
  Anthropic's current commercial data terms suit them.
- Decide on backups (`docs/BACKUPS.md`): conversations live in the same database.
- Try real questions and adjust `CHAT_EFFORT`.

## Tests

- `python -m pytest tests/test_chat_*.py tests/test_dashboard_briefing.py`: no key or network (a scripted stand-in model).
- `node --test tests/js/markdown.test.mjs`: the Markdown renderer.
- `RUN_BROWSER=1 python -m pytest tests/test_chat_browser.py`: real Edge, needs Playwright.
- `RUN_LIVE_CHAT=1 python -m pytest tests/test_chat_live.py -s`: calls the real API with
  your key; costs a little.
