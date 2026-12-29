# CLAUDE.md

Use the terms in `GLOSSARY.md` (Player, Arena, Lane, Pool Play, Ghost Match, Bye, Client, ...) in code, UI and docs.

## Requirements

Product requirements live in `docs/requirements.md`. Read the section for the area you're changing:

- **Global**: iPad first, also desktop and phones. Any UI change.
- **Admin**: Users, Venues, sign-in, tokens, Settings, the admin panel, dev mock events, data retention.
- **Events**: Lane TV, Arenas and Lanes, Players (Late / Left Early / Removed), Pool Play (Round Robin, Swiss), standings, the Bracket, match locking, the Baltimore Floor and Checkfront Bookings.
- **Match scoring**: Rounds, level matches, the Tie Breaker.
- **Tournament**: Event Type, tournament Pool Play and Bracket on Lanes, the Board.
- **Splash Page**: the public page at tapnswitch.com (`site/`), its copy, links and contact address.

## Worktrees

In a git worktree, run `scripts/worktree-setup.sh [base-branch]` before running checks. It links `api/venv` and `app/node_modules` from the main checkout and, given a base branch, confirms HEAD is built on it.

## Checks

Before committing, run `scripts/check.sh`: every check CI runs, with the MongoDB tests in a throwaway container (needs Docker). It exits 1 if anything failed or couldn't run.

## Local testing

After a UI change (app or admin panel), run `scripts/dev-up.sh` and open the changed screens in a browser. It starts the whole stack with mock events and prints the addresses and the Admin sign-in. If it says Docker is not running, ask the user to start it and wait for them before testing. `scripts/dev-up.sh --down` cleans up.

## Agent skills

### Issue tracker

Issues are tracked in GitHub Issues on rkostyn/TapNSwitch via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default five-role vocabulary (needs-triage, needs-info, ready-for-agent, ready-for-human, wontfix). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
