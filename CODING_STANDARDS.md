# Coding Standards

Read at review time. Each rule is a judgement call. Lint (ruff, eslint), types (vue-tsc) and tests run in CI, so they aren't repeated here.

## Domain terms

New names in code, tests, comments and UI use the `GLOSSARY.md` term, never a word it lists under _Avoid_. CI runs `scripts/check-glossary.py` on the plain _Avoid_ words in added prose; review covers code names, qualified entries such as "Round (alone)", and meaning. Watch for terms the glossary defines for something else: a **Bye** is a Bracket seed going through without a Match, so the Player given a Ghost Match is a `ghost_player`, not a `bye`. Pre-existing names a diff only touches are out of scope (#63); sentences a diff rewrites are in scope.

## Standings

Standings are computed only by `live_standings` in `api/app/services/event_stages.py`. Any code that shows or ranks standings calls it; a second `compute_swiss_standings` call site, or reading the stored `swiss_standings` for anything other than Bracket seeding, is a finding.

## Tests

- API tests go through the HTTP routes. Shared setup steps (auth headers, generating Pool Play, playing a match) live in `api/app/tests/helpers.py`. A new test file reuses them instead of defining its own copies.
- Ids such as the Ghost's come from their constant (`GHOST_PLAYER_ID`), not a repeated string literal.
- Frontend rule tests go through the pure rules module (`app/src/scoring/rules.ts`). There is no Vue component test setup.

## Naming pure rules and their wrappers

A pure scoring rule is named for what it decides (`ghostAnswers`). A composable function that applies the rule and saves to the server is named for the saving (`saveGhostAnswer`). Two functions whose names differ by a letter or a plural is a finding.
