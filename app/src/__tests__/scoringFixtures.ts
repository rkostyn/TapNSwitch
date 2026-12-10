// Ready-made Matches for scoring tests. Pair with fakeScoringApi.

import type { MatchContext } from '../match'
import { DEFAULT_MATCH_OPTIONS } from '../scoring/rules'

/** A Pool Play Match between Ana (p1) and Ben (p2), not on a Lane. */
export function eventMatch(overrides: Partial<MatchContext> = {}): MatchContext {
  return {
    matchId: 'match-1',
    eventId: 'event-1',
    player1Id: 'p1',
    player2Id: 'p2',
    roster: [],
    eventName: 'Friday League',
    arenaIds: [],
    arenaLabel: '',
    laneId: null,
    options: { ...DEFAULT_MATCH_OPTIONS },
    bracket: false,
    isFinished: false,
    ...overrides,
  }
}
