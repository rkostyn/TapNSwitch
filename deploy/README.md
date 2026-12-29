# Deploying

    cp .env.example .env        # fill in the secrets and APP_URL
    docker compose up -d --build

The frontend is served on port 8000 and the API on 8001. Set `FRONTEND_PORT`,
`API_PORT` and `API_URL` in `.env` to change them. Data lives in the
`deploy_mongo_data` and `deploy_redis_data` volumes.

Every service has a health check (`docker compose ps` shows them). The API's is
`/healthz`, which answers 503 while MongoDB or Redis is down. The frontend
starts once the API is healthy, so if `up` stops with `dependency failed to
start`, look at `docker compose logs api`.

## Production

The stack runs as production unless `.env` says `ENV=development`; any other
name counts as production too. In production the API refuses to start, and logs
which settings to fix, while:

- `MONGO_PASSWORD`, `REDIS_PASSWORD`, `INITIAL_ADMIN_PASSWORD` or `SECRETS_KEY`
  is empty or the `changeme` that `.env.example` used to ship.
  `.env.example` says how to generate each one.
- `APP_URL` and `CORS_ORIGINS` are both empty. Browsers may call the API only
  from the origins in `CORS_ORIGINS`, or from `APP_URL` when that is empty. A
  wildcard is refused.

Production must sit behind HTTPS. The stock compose file serves plain HTTP, so
put a TLS proxy in front of both the app and the API, and set `APP_URL` and
`API_URL` to their `https://` addresses. The API sends HSTS, and the admin
panel's cookie only travels over HTTPS.

The proxy must pass the `Host` header through unchanged, with the port when it
isn't 443 (nginx: `proxy_set_header Host $http_host;`). The admin panel only
accepts changes, sign-in included, sent from its own address, which is
`https://` plus that `Host`; from anywhere else, plain `http://` included, they
get a 403. The API logs both addresses when it refuses one.

Set `TRUSTED_PROXIES` to that proxy's address, as an IP or CIDR (comma-separated
when there are several). Rate limits then count each client by the address the
proxy adds to `X-Forwarded-For`. While it is empty the header is ignored, and
everyone behind the proxy shares one limit. List the address the API sees: a
proxy running on the Docker host itself usually arrives as the gateway of the
compose network (`docker network inspect deploy_default`). List only proxies,
and let clients reach the API only through them: a listed address can claim to
be any client.

Prometheus metrics are off by default. Set `METRICS_TOKEN` to serve them at the
API's `/metrics`, and have your monitoring send
`Authorization: Bearer <METRICS_TOKEN>`.

An install that still uses `changeme` needs more than a new `.env`: Mongo and
the first Admin keep the password they were created with. Change the Mongo
user's password in `mongosh` (`db.changeUserPassword`) and the Admin's in the
admin panel, then put the new values in `.env` and restart.

## Events and Venues

Everyday groups and tournaments run in the same deployment; a tournament is an
event type chosen when the event is created.

To let someone join, use **create Invite** in the admin panel and send them the
link. It works once, expires in 7 days, and stops working if you lose admin
access.

A Venue is a User on a paid plan. Paid plans aren't built yet, so today every
User has a Floor, Checkfront credentials and Lane TV links, all managed on the
User's page in the admin panel. Set
`SECRETS_KEY` (a Fernet key) before saving Checkfront credentials, and
`APP_URL` so the panel shows full TV and Invite links. Checkfront credentials are never
read from `.env`: each Venue enters its own in Settings and points Checkfront
at its own webhook URL.

On first start after this change the API rewrites event owners from user
names to user ids (Users can then be renamed). Each User edits its
arenas, lanes and lane TV timeout under Settings in the app.

## Backups

All venue data (Users, events, Players, scores) lives in the Mongo volume,
`deploy_mongo_data`. This repo ships no backup scripts: backing up that volume
is the host's job, for example DigitalOcean droplet backups or volume
snapshots. A disk-level backup is taken while Mongo is running, so test a
restore once to be sure the copy comes back cleanly.

The Redis volume, `deploy_redis_data`, needs no backup. Losing it signs everyone
out, of the app and the admin panel, and leaves Lane TVs blank until the next
score. It also resets the rate limits. No Events or scores are lost, and
Matches keep their Locks: all of those are in Mongo.

## Changing an index

The API creates its indexes (`api/app/db/indexes.json`) on every start, but
never changes or drops one. When a release changes the options of an index that
already exists (unique, expiry, partial filter), Mongo refuses the new
definition. The API logs `Could not create index <name> on axes.<collection>;
skipped` and starts anyway, with the old index still in place. To replace it,
from `deploy/`:

1. Find the message, with the index's name and collection, and the error under
   it, which says `IndexOptionsConflict` or `IndexKeySpecsConflict`:

       docker compose logs api | grep -E "Could not create index|IndexOptionsConflict|IndexKeySpecsConflict|DuplicateKey"

2. Stop the API, so nothing is written while the index is missing:

       docker compose stop api

3. Open a Mongo shell on the `axes` database:

       docker compose exec mongo sh -c 'mongosh axes -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin'

   and drop the old index, for example `owner_1` on `floors`:

       db.floors.getIndexes()
       db.floors.dropIndex("owner_1")

4. Start the API, which builds the new index, and check that the message isn't
   logged again. The log still holds the earlier starts, so go by the times:

       docker compose start api
       docker compose logs --timestamps api | grep "Could not create index"

An index whose keys changed has a new name, so it is built without a message and
the old one stays beside it. Drop the old one the same way.

The same message with a `DuplicateKey` error means a unique index can't be built
because the collection already holds duplicates. Dropping an index doesn't help:
remove the duplicates (take a backup first), then restart the API.

## Upgrading Mongo and the other images

`docker-compose.yml` pins the Mongo image to `mongo:8.0` so a new release
can't arrive unannounced. To upgrade, take a backup first, then bump the
pinned tag deliberately and run `docker compose up -d`.

Redis (in `docker-compose.yml`), Python (`api/Dockerfile`), and Node and nginx
(`app/Dockerfile`) are pinned to a minor version the same way: patches arrive
with a pull or rebuild, anything bigger needs the tag changed. Keep Node on the
major version in `.nvmrc`.
