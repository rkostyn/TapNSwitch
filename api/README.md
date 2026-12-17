# Axes API

REST API for scoring and managing axe throwing matches. Built with FastAPI, MongoDB, and Redis.

## Features

- Token-based authentication with rate limiting
- Invite-only user registration via registration tokens
- Hierarchical data model: Events → Matches → Rounds → Throws
- Optimistic locking on events and matches to prevent concurrent write conflicts
- Prometheus metrics at `/metrics`
- Web-based admin panel at `/admin`

## Stack

- **Framework:** FastAPI (async)
- **Database:** MongoDB (via the PyMongo async driver)
- **Cache / Sessions:** Redis
- **Auth:** Bearer tokens (stored as SHA-256 hashes in Redis, TTL 1 week; Clients silently refresh via `POST /auth/refresh` after 12 hours)

## Environment Variables

All variables are read through one `Settings` class in `app/settings.py` (pydantic-settings). Values are stripped, and an empty value counts as unset. `get_settings()` always reflects the current environment (it is rebuilt whenever `os.environ` changes), so tests can use `monkeypatch.setenv`.

### Required

| Variable | Description |
|---|---|
| `MONGODB_URI` | Full MongoDB connection URI, e.g. `mongodb://user:pass@host:27017/admin?replicaSet=rs0&tls=true` |
| `REDIS_URI` | Full Redis connection URI, e.g. `redis://localhost:6379/0` |

### Optional

| Variable | Default | Description |
|---|---|---|
| `ENV` | — | `production` disables the API docs and sends HSTS. `development` replaces a set of mock Events for the initial admin on every start (random Player names): on IATF, Round Robin Events of 3 and 10 Players, and Swiss Tournaments of 5 (2 Swiss Rounds, 2-Round Matches) and 25 (5 Swiss Rounds, 3-Round Matches), both sending the top 8 to the Bracket; on Urban, a Round Robin Event of 4 Players and a Swiss Tournament of 7 Players (3 Swiss Rounds, 2-Round Matches, top 4 to the Bracket) |
| `APP_NAME` | — | Application name shown in OpenAPI UI |
| `LOG_LEVEL` | `INFO` | Python log level |
| `CORS_ORIGINS` | — (all origins) | Comma-separated allowed origins |
| `INITIAL_ADMIN_PASSWORD` | — | If set and no admin exists, create one on startup |
| `INITIAL_ADMIN_USERNAME` | `admin` | Username for that first admin |
| `INITIAL_ADMIN_EMAIL` | `admin@local.dev` | Email for that first admin |
| `SECRETS_KEY` | — | Fernet key that encrypts each account's stored Checkfront secret and webhook key. Needed before credentials can be saved in the admin panel. Make one with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`; changing it makes stored secrets unreadable until re-entered |
| `APP_URL` | — | Public address of the scoring app, used for the lane TV links in the admin panel (e.g. `https://scores.example.com`). Unset: the panel shows paths only |
| `CHECKFRONT_OWNER` | — | Legacy single-venue setup: the user the `CHECKFRONT_API_*`/`CHECKFRONT_WEBHOOK_SECRET` variables belong to, and the owner of Checkfront events imported before events had owners. Ignored for other accounts, and for this one once it saves its own credentials |
| `CHECKFRONT_WEBHOOK_SECRET` | — | Shared secret for the legacy `POST /integrations/checkfront/webhook`; the webhook answers 503 until set |
| `CHECKFRONT_API_URL` | — | Checkfront API base URL, e.g. `https://<site>.checkfront.com/api/3.0` |
| `CHECKFRONT_API_KEY` / `CHECKFRONT_API_SECRET` | — | Checkfront API token; pull sync needs URL, key and secret |
| `CHECKFRONT_API_CLIENT_IP` | `127.0.0.1` | Sent to Checkfront as `X-Forwarded-For` |
| `CHECKFRONT_SYNC_INTERVAL_SECONDS` | `0` | Background pull interval; `0` disables it. Must be an integer. Pull sync fetches Bookings from today forward (webhooks have no date filter) |
| `CHECKFRONT_GROUP_MODE` | `session` | `booking` (one Event per Booking) or `session` (merge by start instant + first item ID); anything else means `session` |
| `CHECKFRONT_PLAYER_FIELD_KEYS` | — | Comma-separated custom field keys holding extra Player names |
| `CHECKFRONT_ACCEPT_STATUSES` | `PAID,CONF,PEND,HOLD,WAIT,STOP,PREP` | Comma-separated Booking statuses to import |
| `CHECKFRONT_PULL_FETCH_DETAIL` | `true` | Fetch each booking's detail during pull; `0`/`false`/`no` turn it off |
| `VENUE_TIMEZONE` | `America/New_York` | Timezone for "today" filters (`CHECKFRONT_TIMEZONE` is the legacy fallback) |

`FORWARDED_ALLOW_IPS` is read by uvicorn, not the app: it lists the proxy IPs whose `X-Forwarded-For` is trusted (default `127.0.0.1`). The app itself does not read `CF-Connecting-IP`.

## Users and Venues

A User signs in to own and run Events; a User is never a Player. A Venue is a User on a paid plan (Baltimore, Durham, ...); paid-plan gating is not built yet, so every User receives a Floor, Lane TV links, and optional Checkfront settings today. Users are identified by `user_id` (a UUID): tokens, Event owners, Floors and Lane links all use it, so a User can be renamed (admin panel) without losing anything. On startup, Events and Lane links stored with a username as owner are rewritten to the id; Checkfront Events stored before owners existed go to `CHECKFRONT_OWNER` (an Event whose owner matches no User is logged and stays hidden).

Each User owns:

- **Its Events.** Only the owning User can see or change an Event, its Matches, Rounds and Throws: any other User gets 404, as if it did not exist. Reading them needs a token too (`GET /event/{id}`, `/match/...`, `/round/...`, `/throw/...`; Throw search needs a `match_id`, `round_id` or `event_id`). A Match outside any Event belongs to whoever created it. Only Lane TVs and the Board are public.
- **A Floor:** its Arenas and their Lanes, starting from the Baltimore layout (6 Arenas, 2 Lanes each) and edited under **Settings → Lanes** in the app (`/floor` routes below). An Arena that an open Event is on cannot be removed or have Lanes added or removed until the Event moves or closes; an Arena keeps at least one Lane.
- **Checkfront credentials,** set by the User under **Settings** in the app (or by an admin in the admin panel): API URL, key and secret (encrypted with `SECRETS_KEY`), optional Player field keys, and a generated webhook key. Its webhook is `POST /integrations/checkfront/webhook/{user_id}` with the key in `X-Checkfront-Webhook-Key`; the background sync pulls every User that has credentials.
- **Lane TV links:** every Lane has a UUID. A TV opens `{APP_URL}/#/tv/{lane_uuid}` and stays on that Lane. Links are listed, copied and replaced under Settings and in the admin panel; removing a Lane or replacing its link retires the old one.
- **A Lane TV timeout** (`tv_idle_minutes`, default 60, `0` = never): a TV goes back to "Waiting for match" once its Lane has had no new score for that long.

The admin panel's user page also sets the password (which signs the User out everywhere), the Venue name and TV timeout, admin access and disabled state, and has **sign out everywhere**. Tokens carry the User's sign-out epoch, so bumping it ends every token at once.

## Lanes, Lane TVs and the Board

When an Event is put on one or more Arenas, its Matches not yet started are dealt round those Arenas' Lanes in the order they will be played (Pool Play first, then the Bracket Round by Bracket Round; Late Players' Matches last). They are dealt again when the schedule changes (generation, late entries, the Bracket) or the Event moves; a Match open on a Client keeps its Lane. Each Lane therefore has a fixed Lane Queue, and On Deck is the Match waiting after the one being thrown.

The scoring Client publishes the live Match to its Lane with `PUT /tv/lane/{lane_id}`: the Lane the Match was dealt onto. A Match without a Lane (a Casual Match, or an Event not yet on an Arena) is not published. A Lane TV listens on `GET /tv/{lane_uuid}/stream` (server-sent events: the Lane's state each time it changes, a keep-alive comment every 15 s, and `event: gone` once the link is replaced or the Lane removed). `live` is null, and the TV shows "Waiting for match", when nothing is published or the score has not changed for the User's TV timeout. If a reverse proxy sits in front of the API, turn off response buffering for `/tv/` (the API sends `X-Accel-Buffering: no` for nginx).

`GET /event/{event_id}/board` (public, so anyone can open it on a phone) is the Board: each of the Event's Lanes with the Match on it and the one On Deck, plus Standings (live from the scores). The app shows it at `/#/board/{event_id}`.

## Swiss

Swiss is paired one Swiss Round at a time, and every Player throws once per Swiss Round. `swiss_matches_per_player` is the number of Swiss Rounds.

- `POST /event/{id}/swiss/generate` pairs Swiss Round 1 at random. Matches carry their `swiss_round`, and the Event its current `swiss_round`.
- `POST /event/{id}/swiss/next-round` pairs the next Swiss Round from the results, once every Match of the current Swiss Round is finished (409 before then unless `?force=true`, which Staff confirm in the app; and 409 once all Swiss Rounds are paired). Matches left open stay playable and count once finished. Players with the same Match record meet (winners against winners, 2-0 against 2-0); an odd one out meets the closest record, and rematches are avoided unless nothing else works. With an odd number of Players, the lowest record without a Ghost Match yet gets one against the Ghost, scored like any other Match. Pairing is only ever done when Staff ask.
- A Player added after play starts joins the Swiss Round in progress (paired with the other new Players, or given a Ghost Match) and is paired normally from the next Swiss Round.

The Bracket takes the top `bracket_size` of the Standings (set on `POST /event`, or `players` on `POST /event/{id}/bracket/generate`; omitted: everyone), seeded opposite: 1 v N, 2 v N-1, middle v middle, with Byes to the top seeds when the field isn't a power of two.

Pool Play Standings (Swiss and Round Robin) rank by Match wins (a level Match counts half; a Ghost Match counts like any other Match), then Rounds won, then the best single Round, then total axe points, then Strength of Schedule (the opponents' Match wins added up). Each standing carries `match_wins` and `strength`.

## Event types

Everyday groups and tournaments run side by side in one deployment. Each event has an `event_type`, `standard` (the default) or `tournament`, chosen with `event_type` on `POST /event`. Checkfront imports are always `standard`, and events stored before the field existed read back as `standard`.

| Behaviour | `standard` | `tournament` |
|-----------|------------|--------------|
| Default `pairing_style` (on creation, and for a stored event without one) | `round_robin` | `swiss` |
| Lane (`arena_id`) on generated swiss/round-robin matches, including late entries | not set (`null`) | dealt round the event's lanes (`red-1`, `red-2`, ...) from its assigned arenas |

`PUT /event/{event_id}/type` with `{"event_type": "standard" | "tournament"}` changes the type and resets `pairing_style` to the new type's default; setting the current type changes nothing. It answers 404 for an unknown Event, 423 once the Event is finished, and 409 once the Event has any Match, or its Pool Play or Bracket has been generated. The style can still be changed afterwards with `PUT /event/{event_id}/swiss-config`. The admin PATCH cannot change `event_type`, so that rule cannot be bypassed.

## Running Locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt   # runtime deps + pytest + ruff

# Start dependencies
docker run -d -p 27017:27017 mongo
docker run -d -p 6379:6379 redis

# Set required environment variables
export MONGODB_URI="mongodb://localhost:27017/admin"
export REDIS_URI="redis://localhost:6379/0"

# Run the API
uvicorn app.main:app --reload --port 8000
```

API docs (Swagger UI) will be available at `http://localhost:8000/`.

## Data Model

```
Event
└── Match (player_1 vs player_2, sequence number)
    └── Round
        └── Throw (player, points, clutch_called, is_premier, is_drop)
```

**Locking:** Events and matches can be locked by a user to prevent concurrent edits. A locked resource can only be modified by the user who locked it, or by an admin.

**Finishing:** Once an event or match is marked finished, no new child records can be created under it.

**Deleting:** `DELETE /event/{id}` also deletes the event's matches, their rounds, and its throws; `DELETE /match/{id}` also deletes the match's rounds and throws. The admin delete for `events` and `matches` does the same.

**Rosters:** each Player has a UUID (`roster[].player_id`) that Matches, Throws, `late_players` and Standings refer to, so renaming moves no scores. `players` lists the names of active Players. Events stored before this use the name as the id. Roster edits are versioned conditional updates, so two Clients editing one roster cannot overwrite each other. Leaving early (Left Early) keeps a Player in the Standings; removing (Removed) does not. Either way their unthrown Pool Play Matches become Ghost Matches for the opponent, and Bracket opponents advance. Arena assignment (`PUT /event/{id}/arenas`) runs under a short Redis lock so two Events cannot claim the same Arena.

## API Overview

### Auth — `/auth`

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/auth/register` | No | Register with an invite token |
| `POST` | `/auth/login` | No | Login, returns bearer token |
| `POST` | `/auth/refresh` | Yes | Issue a fresh bearer token |
| `POST` | `/auth/logout` | Yes | Invalidate current token |
| `GET` | `/auth/user` | Yes | Get current user info |

Login and register expect `credentials` as a base64-encoded `username:password` string.

### Events — `/event`

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/event` | Yes | Create an event; optional `arena_ids` puts it on those colors at once (409, and nothing created, if one is taken); scoring options `tiebreakers` (on: a match level on rounds goes to big axe; off: the higher total wins, level totals tie, bracket matches still go to big axe), `out_of_reach` (off), `play_all_rounds` (on), `finals_rounds_per_match` (quarterfinals, semifinals and final) |
| `GET` | `/event/{event_id}` | Yes | Get event by ID (owning account only) |
| `DELETE` | `/event/{event_id}` | Yes | Delete event |
| `POST` | `/event/{event_id}/lock` | Yes | Lock event |
| `POST` | `/event/{event_id}/unlock` | Yes | Unlock event |
| `POST` | `/event/{event_id}/finish` | Yes | Mark event as finished |
| `POST` | `/event/{event_id}/player` | Yes | Add a Player (or bring back one who left) |
| `PATCH` | `/event/{event_id}/player/{player_id}` | Yes | Rename a Player |
| `PUT` | `/event/{event_id}/player/{player_id}/late` | Yes | Mark late or arrived |
| `POST` | `/event/{event_id}/player/{player_id}/leave` | Yes | Leave early |
| `DELETE` | `/event/{event_id}/player/{player_id}` | Yes | Remove completely |
| `PUT` | `/event/{event_id}/type` | Yes | Set the event type (`standard` or `tournament`); see [Event types](#event-types) |

### Matches — `/match`

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/match` | Yes | Create a match |
| `GET` | `/match/{match_id}` | Yes | Get match by ID |
| `GET` | `/match/event/{event_id}` | Yes | List matches for an event |
| `DELETE` | `/match/{match_id}` | Yes | Delete match |
| `POST` | `/match/{match_id}/lock` | Yes | Lock match |
| `POST` | `/match/{match_id}/unlock` | Yes | Unlock match |
| `POST` | `/match/{match_id}/finish` | Yes | Mark match as finished |

### Rounds — `/round`

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/round` | Yes | Create a round |
| `GET` | `/round/{round_id}` | Yes | Get round by ID |
| `GET` | `/round/match/{match_id}` | Yes | List rounds for a match |
| `DELETE` | `/round/{round_id}` | Yes | Delete round |
| `POST` | `/round/{round_id}/lock` | Yes | Lock round |
| `POST` | `/round/{round_id}/unlock` | Yes | Unlock round |

### Throws — `/throw`

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/throw/submit` | Yes | Submit a throw |
| `GET` | `/throw/{throw_id}` | Yes | Get throw by ID |
| `GET` | `/throw/search` | Yes | Search Throws within a Match, Round or Event (`match_id`, `round_id` or `event_id` required) |
| `DELETE` | `/throw/{throw_id}` | Yes | Delete throw |

### Venue and lanes

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/venue` | No | The default floor layout (signed-out screens): `{"venue", "arenas": [{"arena_id", "name", "color", "text_color", "lanes": [{"lane_id", "label"}]}]}` |
| `GET` | `/lanes` | Yes | The caller's lane board: arenas with the group on each, plus waiting groups |
| `PUT` | `/event/{event_id}/arenas` | Yes | Put a group on one or more arenas |
| `GET` | `/account` · `PUT` `/account` | Yes | The caller's settings: venue name, TV timeout (`tv_idle_minutes`, 0–1440) |
| `GET` / `PUT` / `DELETE` | `/account/checkfront` | Yes | The caller's Checkfront settings (never the secret or webhook key), save them (a blank secret keeps the stored one; the webhook key is returned only when made), or remove them |
| `POST` | `/account/checkfront/test` | Yes | Try the stored credentials: `{"ok", "bookings_today"}`; 409 without credentials, 502 if Checkfront refuses |
| `PUT` | `/account/password` | Yes | Change the caller's password (`current_password`, `new_password` ≥ 8): 403 if the current one is wrong; signs out every other device and returns a fresh token |
| `GET` | `/floor` | Yes | The caller's arenas and lanes, each lane with its TV link UUID |
| `POST` | `/floor/arenas` | Yes | Add an arena: `{"name", "color": "#rrggbb", "lanes": 1-8}` |
| `PATCH` / `DELETE` | `/floor/arenas/{arena_id}` | Yes | Rename / recolor, or remove an arena |
| `POST` | `/floor/arenas/{arena_id}/lanes` | Yes | Add a lane |
| `DELETE` | `/floor/lanes/{lane_id}` | Yes | Remove a lane |
| `POST` | `/floor/lanes/{lane_id}/regenerate` | Yes | Replace a lane's TV link |
| `GET` | `/lanes/{lane_id}/state` | Yes | A lane of the caller's floor: live match and next match |
| `PUT` / `DELETE` | `/tv/lane/{lane_id}` | Yes | Publish / clear the live match on a lane |
| `GET` | `/tv/{lane_uuid}` | No | A lane TV's state (fallback for clients without server-sent events) |
| `GET` | `/tv/{lane_uuid}/stream` | No | A lane TV's state as server-sent events |
| `GET` | `/event/{event_id}/board` | No | Board: Lanes, now / On Deck, Standings |

### Players — `/player`

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/player` | Yes | Create a player |
| `GET` | `/player` | No | List all players |
| `GET` | `/player/{player_id}` | No | Get player by ID |
| `DELETE` | `/player/{player_id}` | Yes | Delete player |

## Admin Panel

A browser-based admin interface is available at `/admin/login`. Requires a user account with `is_admin: true`.

To create an initial admin user:

```bash
python create_admin_user.py --username admin --email admin@example.com
# Use --insert --mongo-uri <uri> to write directly to the database
```

## Code Layout

- `app/routes/` parses input, calls a service or repository, and turns errors into HTTP responses. Services raise the domain errors in `app/services/errors.py`; `app/routes/errors.py` maps them to status codes.
- `app/services/` holds the logic: `tournament.py` (Round Robin pairing, Standings, Brackets), `swiss.py` (Swiss pairing one Swiss Round at a time, Match records, Strength of Schedule), `event_stages.py` (Swiss schedule, late entries, Standings and Bracket for an Event), `match_guards.py` (checks before scoring a Match), `roster.py` and `roster_edits.py` (Player edits and what they do to Matches), `cascade.py` (deleting an Event or Match with its children), `lanes.py` (Lane board, Arena assignment, Venue layout), `floors.py` (each User's Floor and Lane TV links), `lane_dealing.py` (dealing Matches onto Lanes), `access.py` (which User may touch an Event), `lane_status.py` (live Match and On Deck per Lane), `event_board.py` (Board), `checkfront_accounts.py` (per-User Checkfront credentials).
- `app/repositories/` talks to MongoDB, one class per collection; `documents.py` is the single builder for new event and match documents.
- `app/settings.py` reads the environment; `app/db/mongo.py` defines `DB_NAME`.

## Running Tests and Lint

```bash
pip install -r requirements-dev.txt
python -m pytest -q
ruff check .
```

Tests run against in-memory fakes (`app/tests/fakes.py`). The fake Mongo raises `UnsupportedQueryOperator` for any query or update operator it does not implement; add new operators there with real MongoDB semantics and a test in `app/tests/test_fakes.py`. Ruff is configured in `ruff.toml` (pyflakes, pycodestyle errors, isort, bugbear); formatting is not enforced.

The Docker image installs only `requirements.txt` and `.dockerignore` keeps `app/tests` out of it.

## License

AGPLv3 — see [LICENSE](../LICENSE). Venue use and commercial licensing: [LICENSING.md](../LICENSING.md).
