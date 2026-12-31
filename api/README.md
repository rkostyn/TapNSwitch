# Axes API

REST API for scoring and managing axe throwing matches. Built with FastAPI, MongoDB, and Redis.

## Features

- Token-based authentication, with sign-in limited per IP address and per username (10 a minute each)
- Invite-only registration: an Admin creates an Invite in the admin panel
- Hierarchical data model: Events → Matches → Rounds → Throws
- Optimistic locking on events and matches to prevent concurrent write conflicts
- Prometheus metrics at `/metrics`, when `METRICS_TOKEN` is set
- Web-based admin panel at `/admin`

## Stack

- **Framework:** FastAPI (async)
- **Database:** MongoDB (via the PyMongo async driver)
- **Cache / Sessions:** Redis 7 or later
- **Auth:** Bearer tokens (stored as SHA-256 hashes in Redis, TTL 1 week; admin panel sessions 1 hour)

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
| `ENV` | `development` | Anything other than `development` is production: no API docs, HSTS, CORS limited to `CORS_ORIGINS`, and no start while `INITIAL_ADMIN_PASSWORD`, `SECRETS_KEY` or the password in `MONGODB_URI` or `REDIS_URI` is empty or `changeme`. The stock deploy sets `production`. `development` recreates mock events for the initial admin on every start, with random names. On IATF: Round Robin events of 3 and 10 Players, and Swiss tournaments of 5 (2 Swiss Rounds, 2-round matches) and 25 (5 Swiss Rounds, 3-round matches), both with the top 8 to the Bracket. On Urban: a Round Robin event of 4 Players and a Swiss tournament of 7 (3 Swiss Rounds, 2-round matches, a Ghost Match each Swiss Round, top 4 to the Bracket) |
| `APP_NAME` | — | Application name shown in OpenAPI UI |
| `LOG_LEVEL` | `INFO` | Python log level |
| `CORS_ORIGINS` | `APP_URL`; all origins in development | Comma-separated allowed origins. Production refuses a wildcard, and needs this or `APP_URL` |
| `TRUSTED_PROXIES` | — | Comma-separated IPs and CIDRs of the proxies in front of the API. A request from one of them is rate limited by the client address in its `X-Forwarded-For`; from anywhere else the header is ignored. Anything that isn't an address stops the API starting |
| `METRICS_TOKEN` | — | Turns on Prometheus metrics at `/metrics`, which then require `Authorization: Bearer <METRICS_TOKEN>`. Unset: `/metrics` answers 404 |
| `INITIAL_ADMIN_PASSWORD` | — | If set and no admin exists, create one on startup |
| `INITIAL_ADMIN_USERNAME` | `admin` | Username for that first admin |
| `INITIAL_ADMIN_EMAIL` | `admin@local.dev` | Email for that first admin |
| `SECRETS_KEY` | — | Fernet key that encrypts each User's stored booking system API key and secret, and its Checkfront webhook key. Needed before credentials can be saved in the admin panel. Make one with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`; changing it makes them unreadable: enter the API key and secret again and create a new webhook key (Settings and the admin panel say which) |
| `APP_URL` | — | Public address of the scoring app, used for the Invite and lane TV links in the admin panel (e.g. `https://scores.example.com`). Unset: the panel shows paths only. Also the allowed origin in production when `CORS_ORIGINS` is empty |
| `CHECKFRONT_API_CLIENT_IP` | `127.0.0.1` | Sent to Checkfront as `X-Forwarded-For` |
| `CHECKFRONT_SYNC_INTERVAL_SECONDS` | `0` | Background pull interval; `0` disables it. Must be an integer |
| `CHECKFRONT_GROUP_MODE` | `session` | `booking` (one event per booking) or `session` (merge by time slot + item); anything else means `session` |
| `CHECKFRONT_PLAYER_FIELD_KEYS` | — | Comma-separated custom field keys holding extra thrower names |
| `CHECKFRONT_ACCEPT_STATUSES` | `PAID,CONF,PEND,HOLD,WAIT` | Comma-separated booking statuses to import |
| `CHECKFRONT_PULL_FETCH_DETAIL` | `true` | Fetch each booking's detail during pull; `0`/`false`/`no` turn it off |
| `VENUE_TIMEZONE` | `America/New_York` | Timezone for "today" filters (`CHECKFRONT_TIMEZONE` is the legacy fallback) |

`TRUSTED_PROXIES` alone decides whose `X-Forwarded-For` counts. uvicorn has its own handling of that header, which trusts `127.0.0.1` (or `FORWARDED_ALLOW_IPS`) and rewrites the address before the app sees it, so always start the API with `--no-proxy-headers`, as the Dockerfile does. The app does not read `CF-Connecting-IP`.

## Venue accounts

A User is who signs in (Baltimore, Durham, ...), never a Player. Users are identified by `user_id` (a UUID): tokens, Event owners, Floors and lane links all use it, so a User can be renamed (admin panel) without losing anything. On startup, events and lane links stored with a user *name* as owner are rewritten to the id. An event whose owner matches no User, including Checkfront imports stored before Events had owners, is logged and stays hidden.

Each account owns:

- **Its events.** Only the owning account can see or change an event, its matches, rounds and throws: any other account gets 404, as if it did not exist. Reading them needs a token too (`GET /event/{id}`, `/match/...`, `/round/...`, `/throw/...`; throw search needs a `match_id`, `round_id` or `event_id`). A match outside any event belongs to whoever created it. Only lane TVs and the tournament board are public.
- **A floor:** its colored arenas and their lanes, starting from the Baltimore layout (6 arenas, 2 lanes each) and edited under **Settings → Lanes** in the app (`/floor` routes below). An arena that an open group is on cannot be removed or have lanes added or removed until the group moves or closes; an arena keeps at least one lane.
- **Checkfront credentials,** set by the User under **Settings** in the app (or by an Admin in the admin panel): API URL, key and secret (the key and secret are encrypted with `SECRETS_KEY` and never shown again), optional Player field keys, and a generated webhook key. The API URL of any booking system must be https on a public address; that is checked on save and again on every request. Its webhook is `POST /integrations/checkfront/webhook/{user_id}` with the key in `X-Checkfront-Webhook-Key`; the background sync pulls every User that has credentials.
- **Lane TV links:** every lane has a UUID. A TV opens `{APP_URL}/#/tv/{lane_uuid}` and stays on that lane. Links are listed, copied and replaced under Settings and in the admin panel; removing a lane or replacing its link retires the old one.
- **A lane TV timeout** (`tv_idle_minutes`, default 60, `0` = never): a TV goes back to "Waiting for match" once its lane has had no new score for that long.

The admin panel's user page also sets the password (which signs the User out everywhere), the venue name and TV timeout, admin access and disabled state, and has **sign out everywhere**. App and admin panel tokens carry the User's sign-out epoch, so bumping it ends every session at once; a new password, disabling, revoking admin and **sign out everywhere** all bump it. Every admin panel request also looks the User up, and is refused once they are gone, disabled or no longer an Admin.

## Lanes, lane TVs and the tournament board

When an Event is put on one or more Arenas, its Matches not yet started are dealt onto those Arenas' Lanes in the order they will be thrown (Pool Play first, then the Bracket round by round; Late Players' Matches last), each to the shortest Lane Queue, counting a Match being thrown. A dealt Match keeps its Lane when others are added (the next Swiss Round, late entrants, the Bracket); only the new ones are dealt. When the Event's Arenas change, all its waiting Matches are dealt again; a Match open on a Client keeps its Lane. Each Lane therefore has a fixed Lane Queue, and the first Match in it is On Deck.

The scoring Client publishes the live match to its lane with `PUT /tv/lane/{lane_id}`: the lane the match was dealt onto. A match without a lane (a Casual Match, or one whose Event is not on an Arena yet) is not published. The body must be what the app sends (`app/models/tv.py`, matching `app/src/tvSnapshot.ts`): anything else is a 422, and over 32 kB a 413. A lane TV listens on `GET /tv/{lane_uuid}/stream` (server-sent events: the lane's state each time it changes, a keep-alive comment every 15 s, and `event: gone` once the link is replaced or the lane removed). `live` is null, and the TV shows "Waiting for match", when nothing is published or the score has not changed for the User's Lane TV timeout; the Board then stops showing that match as "now" too. `venue` is the venue name, or null when none is set: public payloads never carry the sign-in name or user id. If a reverse proxy sits in front of the API, turn off response buffering for `/tv/` (the API sends `X-Accel-Buffering: no` for nginx).

`GET /event/{event_id}/board` (public, so anyone can open it on a phone) is the tournament board: each of the event's lanes with the match on it and the one on deck, plus standings (live from the scores until swiss scores are generated). The app shows it at `/#/board/{event_id}`.

## Swiss

Swiss is paired a round at a time, and every thrower plays once per round. `swiss_matches_per_player` is the number of Swiss rounds.

- `POST /event/{id}/swiss/generate` pairs round 1 at random. Matches carry their `swiss_round`, and the event its current `swiss_round`.
- `POST /event/{id}/swiss/next-round` pairs the next Swiss Round from the results, once every Match of the current Swiss Round is finished (409 before then unless `?force=true`, which Staff confirm in the app; and 409 once all Swiss Rounds are paired). Matches left open stay playable and count once finished. Players with the same match record meet (winners against winners, 2-0 against 2-0); an odd one out meets the closest record, and rematches are avoided unless nothing else works. With an odd number of Players, the lowest record without a Ghost Match yet gets one against the Ghost, scored like any other Match. Pairing is only ever done when Staff ask.
- A Player added to a Standard Event after play starts joins the Swiss Round in progress (paired with the other new Players, or a Ghost Match) and is paired normally from the next one.
- A Tournament's Players are locked from the first Throw of Swiss Round 1 until `POST /event/{id}/swiss/scores`: adding, leaving early, removing and returning answer 409, and a Booking update adds no names. The first Throw sets `players_locked_at` before it is stored (deleting the only Throw clears it), and a roster write only applies while that and `standings_generated_at` are as it read them, so a Player can't be added alongside the first Throw. The Event returns the result as `players_locked`, and as `closed_to_new_players` (nobody new, for the rest of the Event). Pairing more Matches clears the generated scores, which locks the Players again.

`POST /event/{id}/swiss/scores` and `POST /event/{id}/bracket/generate` answer 409 while a Pool Play Match is unfinished (Swiss or Round Robin), with `detail.unfinished` saying how many, unless `?force=true`.

The bracket takes the top `bracket_size` of the standings (set on `POST /event`, or `players` on `POST /event/{id}/bracket/generate`; omitted: everyone), seeded opposite: 1 v N, 2 v N-1, middle v middle, with byes to the top seeds when the field isn't a power of two.

Pool Play standings (Swiss and Round Robin) rank by match wins (a Ghost Match counts like any other, a level match half), then rounds won, then the best single round, then total axe points, then Strength of Schedule (the opponents' match wins added up, over finished Matches and counting Removed opponents). Each standing carries `match_wins` and `strength_of_schedule`.

## Event types

Everyday groups and tournaments run side by side in one deployment. Each event has an `event_type`, `standard` (the default) or `tournament`, chosen with `event_type` on `POST /event`. Checkfront imports are always `standard`, and events stored before the field existed read back as `standard`.

| Behaviour | `standard` | `tournament` |
|-----------|------------|--------------|
| Default `pairing_style` (on creation, and for a stored event without one) | `round_robin` | `swiss` |
| Lane (`arena_id`) on generated swiss/round-robin matches, including late entries | not set (`null`) | dealt onto the event's lanes (`red-1`, `red-2`, ...) from its assigned arenas |

`PUT /event/{event_id}/type` with `{"event_type": "standard" | "tournament"}` changes the type and resets `pairing_style` to the new type's default; setting the current type changes nothing. It answers 404 for an unknown event, 423 once the event is finished, and 409 once the event has any match, or its group stage or bracket has been generated. The style can still be changed afterwards with `PUT /event/{event_id}/swiss-config`. The admin PATCH cannot change `event_type`, so that rule cannot be bypassed.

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
uvicorn app.main:app --reload --port 8000 --no-proxy-headers
```

API docs (Swagger UI) will be available at `http://localhost:8000/`.

## Data Model

```
Event
└── Match (player_1 vs player_2, sequence number)
    └── Round
        └── Throw (player, points, clutch_called, is_drop)
```

**Locking:** Events and matches can be locked by a user to prevent concurrent edits. A Match is locked by a Client, not a User, and only that Client can change it until another takes it over. The Lock covers its Rounds and Throws. A Client that loses it while a Throw is being written gets a `423` naming the new holder, and the write is undone: MongoDB may be a standalone server without transactions, so the Lock is read again after the write (`app/services/throw_writes.py`). Each write stamps the Throw with a `write_id`, and only a Throw still carrying that stamp is undone, never one changed since. A Tie Breaker Throw is stored on its Match, so that write checks the Lock itself.

**Finishing:** Once an event or match is marked finished, no new child records can be created under it.

**Deleting:** `DELETE /event/{id}` also deletes the event's matches, their rounds, and its throws; `DELETE /match/{id}` also deletes the match's rounds and throws. The admin delete for `events` and `matches` does the same. Deleting an Event first remembers its Bookings in `deleted_bookings` (User, `source` and Booking id), and a Sync or webhook ignores those (the webhook answers 202), so they don't create it again. Deleting a User in the admin panel signs them out everywhere and removes all their Events, their Matches outside any Event, their Floor and their Lane TV links. Admins can't delete their own User (`409`). A token whose User is gone or disabled is refused.

**Rosters:** each Player has a UUID (`roster[].player_id`) that matches, throws, `late_players` and standings refer to, so renaming moves no scores. `players` lists the names of active Players. Events stored before this use the name as the id. Roster edits are versioned conditional updates, so two Clients editing one roster cannot overwrite each other. Leaving early keeps a Player in the standings; removing does not. Either way their unthrown Pool Play Matches become Ghost Matches for the opponent, and bracket opponents advance. Arena assignment (`PUT /event/{id}/arenas`) runs under a short Redis lock so two Events cannot claim the same arena, and every deal of matches onto lanes runs under it too. Should the lock expire on a slow assignment, the write is still refused (409) if the Event moved or closed meanwhile, or if another open event has the arena: a unique index on open events' `owner` and `arena_ids` sees to that.

### How stored data changes

Stored documents carry no schema version. A change to what is stored is handled in one of three ways:

- **Startup migrations** (`app/bootstrap/`, called from `lifespan` in `app/main.py`) rewrite older documents: `migrate_owners.py`, `migrate_tie_breakers.py`, `remove_twin_rounds.py`. They run on every start, so each must be safe to repeat: it finds the documents still in the old form, and does nothing when there are none. What it can't decide it leaves alone and logs.
- **Defaults on reading.** A field added later has a default in its model, or where it is read (`ruleset_or_default`), so an older document loads without being rewritten. A field no longer used, such as `venue_id` and `is_premier` on Throws or `is_locked` on Rounds, is ignored on reading and not removed from the store.
- **Expiry.** Events, Matches, Rounds, Throws and the remembered Bookings of deleted Events are deleted a year after their `timestamp` by TTL indexes, so their older forms go away by themselves. Users, Floors and Lane TV links don't expire: code that reads those must cope with the oldest form until a migration rewrites it.

Indexes are listed in `app/db/indexes.json` and created on every start (`app/db/indexes.py`). One that can't be built, because its definition changed or the data holds duplicates, is logged and skipped. An existing index is never changed or dropped; [deploy/README.md](../deploy/README.md#changing-an-index) has the steps to do that by hand.

## API Overview

### Auth — `/auth`

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/auth/register` | No | Create a User from an Invite: `username`, `email`, `password` and `invite`. 400 if the Invite is unknown, used or expired, or its creator is no longer an active Admin |
| `POST` | `/auth/login` | No | Login, returns bearer token |
| `POST` | `/auth/refresh` | Yes | A new token in place of the presented one, which stops working 60 seconds later |
| `POST` | `/auth/logout` | Yes | Invalidate current token |
| `GET` | `/auth/user` | Yes | Get current user info |

Login expects `credentials` as a base64-encoded (UTF-8) `username:password` string.

**Invites:** an Admin creates one under **create Invite** in the admin panel, which shows its link, `{APP_URL}/#/invite/{token}`, only then. The `invites` collection keeps a SHA-256 hash of the token, who created it, when, and when it expires (7 days). Registering checks that the creator is still an Admin and not disabled, so an Invite stops working when they lose admin access. Registering takes the Invite out of the store before creating the User, so it works once even for two requests at the same time, and puts it back if no User was created.

### Events — `/event`

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/event` | Yes | Create an Event; optional `arena_ids` puts it on those Arenas at once (409, and nothing created, if one is taken); scoring options `tiebreakers` (on: a Match level on Rounds goes to a Tie Breaker; off: the higher total wins, level totals tie, Bracket Matches still go to a Tie Breaker), `out_of_reach` (off), `play_all_rounds` (on), `finals_rounds_per_match` (quarterfinals, semifinals and final) |
| `GET` | `/event/{event_id}` | Yes | Get event by ID (owning account only) |
| `DELETE` | `/event/{event_id}` | Yes | Delete an Event, open or closed, with everything in it; its Bookings are not imported again |
| `POST` | `/event/{event_id}/lock` | Yes | Lock event |
| `POST` | `/event/{event_id}/unlock` | Yes | Unlock event |
| `POST` | `/event/{event_id}/finish` | Yes | Mark event as finished |
| `POST` | `/event/{event_id}/player` | Yes | Add a Player (or bring back one who left early). A Removed Player's name answers 409 with who was `removed` and their scores, unless `as_new` is true |
| `PATCH` | `/event/{event_id}/player/{player_id}` | Yes | Rename a thrower |
| `PUT` | `/event/{event_id}/player/{player_id}/late` | Yes | Mark late or arrived |
| `POST` | `/event/{event_id}/player/{player_id}/leave` | Yes | Leave early |
| `POST` | `/event/{event_id}/player/{player_id}/return` | Yes | Bring back a Player who left early or was Removed, with their scores |
| `DELETE` | `/event/{event_id}/player/{player_id}` | Yes | Remove completely |
| `PUT` | `/event/{event_id}/type` | Yes | Set the event type (`standard` or `tournament`); see [Event types](#event-types) |

### Matches — `/match`

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/match` | Yes | Create a match |
| `GET` | `/match/{match_id}` | No | Get match by ID |
| `GET` | `/match/event/{event_id}` | No | List matches for an event |
| `DELETE` | `/match/{match_id}` | Yes | Delete match |
| `POST` | `/match/{match_id}/lock` | Yes | Lock match |
| `POST` | `/match/{match_id}/unlock` | Yes | Unlock match |
| `POST` | `/match/{match_id}/finish` | Yes | Mark match as finished; 409 until it is decided, by its Tie Breaker if it goes to one |
| `POST` | `/match/{match_id}/reopen` | Yes | Reopen a finished match; 409 once a bracket winner has gone through |
| `PUT` | `/match/{match_id}/tie-breaker/{throw_id}` | Yes | Replace a throw's score in the latest Tie Breaker attempt; 409 for an earlier attempt, 423 once the match is finished |

### Rounds — `/round`

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/round` | Yes | Create a round |
| `GET` | `/round/{round_id}` | No | Get round by ID |
| `GET` | `/round/match/{match_id}` | No | List rounds for a match |
| `DELETE` | `/round/{round_id}` | Yes | Delete round |

### Throws — `/throw`

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/throw/submit` | Yes | Submit a throw. 409 if its Round isn't one of the Match's, 422 if its Player isn't (the Ghost is a Player of its Ghost Match) |
| `GET` | `/throw/{throw_id}` | No | Get throw by ID |
| `GET` | `/throw/search` | No | Search throws by player/round/match/event |
| `PUT` | `/throw/{throw_id}` | Yes | Replace a throw's score |
| `DELETE` | `/throw/{throw_id}` | Yes | Delete throw |

Submitting, replacing or deleting a throw in a finished match recomputes its winner, or reopens it when the change leaves it needing a Tie Breaker.

### Venue and lanes

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/venue` | No | The default floor layout (signed-out screens): `{"venue", "arenas": [{"arena_id", "name", "color", "text_color", "lanes": [{"lane_id", "label"}]}]}` |
| `GET` | `/lanes` | Yes | The caller's lane board: arenas with the group on each, plus waiting groups |
| `PUT` | `/event/{event_id}/arenas` | Yes | Put a group on one or more arenas |
| `GET` | `/account` · `PUT` `/account` | Yes | The caller's settings: venue name, TV timeout (`tv_idle_minutes`, 0–1440) |
| `GET` / `PUT` / `DELETE` | `/account/checkfront` | Yes | The caller's Checkfront settings (never the secret or webhook key), save them (a field left out, or a blank key or secret, keeps the stored one; the webhook key is returned only when made), or remove them |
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
| `GET` | `/event/{event_id}/board` | No | Tournament board: lanes, now / on deck, standings |

## Admin Panel

A browser-based admin interface is available at `/admin/login`. Requires a User with `is_admin: true`, checked on every request.

Every request under `/admin` other than `GET`, `HEAD` and `OPTIONS`, sign-in included, must carry an `Origin` (or a `Referer` when there is no `Origin`) that matches the panel's own origin, or it gets a `403`. That origin is the `Host` header with `https` in production and the request's own scheme in development, so a proxy must pass `Host` through. Scripts that call these routes have to send `Origin` themselves.

To create an initial admin user:

```bash
python create_admin_user.py --username admin --email admin@example.com
# Use --insert --mongo-uri <uri> to write directly to the database
```

## Code Layout

- `app/routes/` parses input, calls a service or repository, and turns errors into HTTP responses. Services raise the domain errors in `app/services/errors.py`; `app/routes/errors.py` maps them to status codes.
- `app/services/` holds the logic: `tournament.py` (round robin pairing, standings, brackets), `swiss.py` (Swiss pairing a round at a time, match records, Strength of Schedule), `event_stages.py` (swiss schedule, late entries, standings and bracket for an event), `match_guards.py` (checks before scoring a match), `throw_writes.py` (writing a Throw, undone if the Lock is lost meanwhile), `roster.py` and `roster_edits.py` (Player edits and what they do to matches), `cascade.py` (deleting an event or match with its children), `lanes.py` (lane board, arena assignment, venue layout), `floors.py` (each User's Floor and lane TV links), `lane_dealing.py` (dealing matches onto lanes), `access.py` (which User may touch an event), `lane_status.py` (the live Match and the one On Deck per Lane), `event_board.py` (the Board), `checkfront_accounts.py` (per-User Checkfront credentials).
- `app/repositories/` talks to MongoDB, one class per collection; `documents.py` is the single builder for new event and match documents. Floors and Lane TV links (`floors`, `lane_links`) have no repository: `app/services/floors.py` reads and writes both, because they change together.
- `app/settings.py` reads the environment; `app/db/mongo.py` defines `DB_NAME`.

## Running Tests and Lint

```bash
pip install -r requirements-dev.txt
python -m pytest -q
ruff check .
```

Tests run against in-memory fakes (`app/tests/fakes.py`). The fake Mongo raises `UnsupportedQueryOperator` for any query, update, sort or aggregate stage it does not implement; add what you need there with real MongoDB semantics and a test in `app/tests/test_fakes.py`. Ruff is configured in `ruff.toml` (pyflakes, pycodestyle errors, isort, bugbear); formatting is not enforced.

The Docker image installs only `requirements.txt` and `.dockerignore` keeps `app/tests` out of it.

## License

AGPLv3 — see [LICENSE](../LICENSE). Venue use and commercial licensing: [LICENSING.md](../LICENSING.md).
