# Coding Standards

Read at review time. Each rule is a judgement call. Lint (ruff, eslint), types (vue-tsc) and tests run in CI, so they aren't repeated here.

## Domain terms

New names in code, tests, comments and UI use the `GLOSSARY.md` term, never a word it lists under _Avoid_. CI runs `scripts/check-glossary.py` on the plain _Avoid_ words in added prose; review covers code names, qualified entries such as "Round (alone)", and meaning. Watch for terms the glossary defines for something else: a **Bye** is a Bracket seed going through without a Match, so the Player given a Ghost Match is a `ghost_player`, not a `bye`. Pre-existing names a diff only touches are out of scope (#63); sentences a diff rewrites are in scope.

## Standings

Standings are computed only by `live_standings` in `api/app/services/event_stages.py`. Any code that shows or ranks standings calls it; a second `compute_swiss_standings` call site, or reading the stored `swiss_standings` for anything other than Bracket seeding, is a finding.

## Tests

- API tests go through the HTTP routes. Shared setup steps (auth headers, generating Pool Play, playing a match, Clients and the Lock, venue accounts) live in `api/app/tests/helpers.py`. A new test file reuses them instead of defining its own copies or importing another test file's.
  - Exception: what a route can't reach, such as a unique index or two writes racing, is tested at the repository or service, against a real MongoDB (`pytest.mark.mongo` and the `real_mongo` fixture), and so are startup steps in `app/bootstrap`. Keep such a test to what the routes can't show.
- Ids such as the Ghost's come from their constant (`GHOST_PLAYER_ID`), not a repeated string literal.
- Frontend rule tests go through the pure rules module (`app/src/scoring/rules.ts`), in node.
- Components and composables are tested mounted, in jsdom (specs under `app/src/components/__tests__` and `app/src/composables/__tests__`, with `@vue/test-utils`), driven the way Staff use them, such as tapping pad buttons (`scoreBoardHarness.ts`). They run against the fake server `app/src/__tests__/fakeScoringApi.ts`, never by mocking the composable under test.

## Naming pure rules and their wrappers

A pure scoring rule is named for what it decides (`ghostAnswers`). A composable function that applies the rule and saves to the server is named for the saving (`saveGhostAnswer`). Two functions whose names differ by a letter or a plural is a finding.
