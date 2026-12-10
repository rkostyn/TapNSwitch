# Deploying

    cp .env.example .env        # edit secrets
    docker compose up -d --build

The frontend is served on port 8000 and the API on 8001. Set `FRONTEND_PORT`,
`API_PORT` and `API_URL` in `.env` to change them. Data lives in the
`deploy_mongo_data` and `deploy_redis_data` volumes.

Everyday groups and tournaments run in the same deployment; a tournament is an
event type chosen when the event is created.

Each user is a venue account with its own floor, Checkfront credentials and
lane TV links, all managed on the user's page in the admin panel. Set
`SECRETS_KEY` (a Fernet key) before saving Checkfront credentials, and
`APP_URL` so the panel shows full TV links. An existing single-venue setup
with `CHECKFRONT_API_*` in `.env` keeps working once `CHECKFRONT_OWNER` names
the account those credentials (and its earlier imported events) belong to.

On first start after this change the API rewrites event owners from user
names to user ids (accounts can then be renamed). Set `CHECKFRONT_OWNER`
before that start so earlier Checkfront imports land on the right account;
the migration is safe to run again if you set it later. Each account edits
its arenas, lanes and lane TV timeout under Settings in the app.

## Backups

All venue data (Users, events, Players, scores) lives in the Mongo volume,
`deploy_mongo_data`. This repo ships no backup scripts: backing up that volume
is the host's job, for example DigitalOcean droplet backups or volume
snapshots. A disk-level backup is taken while Mongo is running, so test a
restore once to be sure the copy comes back cleanly.

## Upgrading Mongo

`docker-compose.yml` pins the Mongo image to `mongo:8.0` so a new release
can't arrive unannounced. To upgrade, take a backup first, then bump the
pinned tag deliberately and run `docker compose up -d`.
