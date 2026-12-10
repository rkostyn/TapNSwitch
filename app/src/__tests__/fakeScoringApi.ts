// An in-memory stand-in for the scoring endpoints of '../api' (Rounds,
// Throws, the Tie Breaker, finishing a Match), so composables and components
// run their real sync code against something that behaves like the server.
//
// Use it from a spec with vi.mock (paths relative to the spec):
//
//   import { fakeScoringApi } from '<path>/__tests__/fakeScoringApi'
//   vi.mock('<path>/api', async () => (await import('<path>/__tests__/fakeScoringApi')).fakeApiModule())
//   beforeEach(() => fakeScoringApi.reset())
//
// Then read what was saved (fakeScoringApi.throws, .rounds, .tieBreaker(matchId)),
// seed a Match before loading it (seedRound, seedThrow), or make the next call
// to an endpoint fail (failNext('submitThrow')).

import { vi } from 'vitest'
import type { ApiRound, ApiThrow, ApiTieBreakerAttempt } from '../api'

type Endpoint = 'startRound' | 'getRoundsByMatch' | 'submitThrow' | 'getThrows' | 'deleteThrow' | 'finishMatch' | 'getMatch'

const BULL = 5
const MISSED_CLUTCH_LIMIT = 3

/** The phase the next attempt is thrown in, as the API works it out (app/services/tie_breaker.py). */
function nextPhase(attempts: ApiTieBreakerAttempt[]): 'bull' | 'clutch' {
  let phase: 'bull' | 'clutch' = 'bull'
  let missed = 0
  for (const a of attempts) {
    const [t1, t2] = a.throws
    if (!t1 || !t2 || t1.points !== t2.points) continue
    if (phase === 'bull') {
      if (t1.points === BULL) phase = 'clutch'
    } else if (t1.points > 0) {
      missed = 0
    } else if (++missed >= MISSED_CLUTCH_LIMIT) {
      phase = 'bull'
      missed = 0
    }
  }
  return phase
}

function createFakeScoringApi() {
  let rounds: ApiRound[] = []
  let throws: ApiThrow[] = []
  let tieBreakers: Record<string, ApiTieBreakerAttempt[]> = {}
  let finished: string[] = []
  let failures: Partial<Record<Endpoint, number>> = {}
  let ids = 0
  const nextId = (prefix: string) => `${prefix}-${++ids}`

  // A rejected promise for the next `failNext` call to `name`, if any
  function failure(name: Endpoint): Error | null {
    const left = failures[name] ?? 0
    if (!left) return null
    failures[name] = left - 1
    return new Error(`fake ${name} failed`)
  }

  const endpoints = {
    startRound: vi.fn(async (matchId: string, player1Id: string, player2Id: string, sequence: number): Promise<ApiRound> => {
      const err = failure('startRound')
      if (err) throw err
      const round = {
        round_id: nextId('round'), match_id: matchId, player_1_id: player1Id, player_2_id: player2Id,
        sequence, timestamp: new Date().toISOString(),
      }
      rounds.push(round)
      return round
    }),
    getRoundsByMatch: vi.fn(async (matchId: string): Promise<ApiRound[]> => {
      const err = failure('getRoundsByMatch')
      if (err) throw err
      return rounds.filter(r => r.match_id === matchId)
    }),
    submitThrow: vi.fn(async (input: {
      playerId: string; roundId?: string; tieBreakerAttempt?: number; matchId: string; eventId?: string | null
      points: number; isDrop?: boolean; clutchCalled?: boolean
    }): Promise<string> => {
      const err = failure('submitThrow')
      if (err) throw err
      if (input.tieBreakerAttempt) return addTieBreakerThrow(input.matchId, input.tieBreakerAttempt, input)
      if (!input.roundId) throw new Error('fake submitThrow: a Throw needs a roundId or a tieBreakerAttempt')
      const t = seedThrow({
        player_id: input.playerId, round_id: input.roundId, match_id: input.matchId, event_id: input.eventId ?? null,
        points: input.points, is_drop: input.isDrop ?? false, clutch_called: input.clutchCalled ?? false,
      })
      return t.throw_id
    }),
    getThrows: vi.fn(async (criteria: { matchId?: string; roundId?: string }): Promise<ApiThrow[]> => {
      const err = failure('getThrows')
      if (err) throw err
      return throws.filter(t =>
        (!criteria.matchId || t.match_id === criteria.matchId) && (!criteria.roundId || t.round_id === criteria.roundId))
    }),
    deleteThrow: vi.fn(async (throwId: string): Promise<void> => {
      const err = failure('deleteThrow')
      if (err) throw err
      throws = throws.filter(t => t.throw_id !== throwId)
    }),
    getMatch: vi.fn(async (matchId: string) => {
      const err = failure('getMatch')
      if (err) throw err
      return { match_id: matchId, tie_breaker: tieBreakers[matchId] ?? [] }
    }),
    finishMatch: vi.fn(async (matchId: string) => {
      const err = failure('finishMatch')
      if (err) throw err
      finished.push(matchId)
      return { match_id: matchId, is_finished: true }
    }),
  }

  // Like the API: a Throw goes into the current attempt, or opens the next one
  // once the current one is thrown and level; anything else is refused
  function addTieBreakerThrow(
    matchId: string, attempt: number,
    input: { playerId: string; points: number; isDrop?: boolean; clutchCalled?: boolean },
  ): string {
    const attempts = (tieBreakers[matchId] ??= [])
    const current = attempts[attempts.length - 1]
    const thrown = { throw_id: nextId('throw'), timestamp: new Date(Date.UTC(2026, 0, 1) + ids * 1000).toISOString(),
      player_id: input.playerId, points: input.points, clutch_called: !!input.clutchCalled, is_drop: !!input.isDrop }
    if (attempt === attempts.length + 1) {
      if (current && (current.throws.length < 2 || current.throws[0]!.points !== current.throws[1]!.points)) {
        throw new Error(`fake submitThrow: attempt ${attempts.length} is not thrown and level`)
      }
      attempts.push({ phase: nextPhase(attempts), throws: [thrown] })
    } else if (attempt === attempts.length && current && !current.throws.some(t => t.player_id === input.playerId)) {
      current.throws.push(thrown)
    } else {
      throw new Error(`fake submitThrow: no Throw by ${input.playerId} in Tie Breaker attempt ${attempt}`)
    }
    return thrown.throw_id
  }

  /** Store a Round as if a Client had created it. */
  function seedRound(matchId: string, sequence: number, player1Id = 'p1', player2Id = 'p2'): ApiRound {
    const round = {
      round_id: nextId('round'), match_id: matchId, player_1_id: player1Id, player_2_id: player2Id,
      sequence, timestamp: new Date().toISOString(),
    }
    rounds.push(round)
    return round
  }

  /** Store a Throw as if a Client had submitted it. */
  function seedThrow(t: Omit<ApiThrow, 'throw_id' | 'timestamp'>): ApiThrow {
    // Strictly increasing timestamps keep the Throws in the order they were made
    const stored = { ...t, throw_id: nextId('throw'), timestamp: new Date(Date.UTC(2026, 0, 1) + ids * 1000).toISOString() }
    throws.push(stored)
    return stored
  }

  return {
    endpoints,
    get rounds() { return rounds },
    get throws() { return throws },
    get finished() { return finished },
    /** A Match's Tie Breaker attempts as the server stored them. */
    tieBreaker(matchId: string): ApiTieBreakerAttempt[] { return tieBreakers[matchId] ?? [] },
    seedRound,
    seedThrow,
    /** Make the next `times` calls to `name` reject. */
    failNext(name: Endpoint, times = 1) {
      failures[name] = (failures[name] ?? 0) + times
    },
    reset() {
      rounds = []
      throws = []
      tieBreakers = {}
      finished = []
      failures = {}
      ids = 0
      for (const fn of Object.values(endpoints)) fn.mockClear()
    },
  }
}

export const fakeScoringApi = createFakeScoringApi()

/**
 * A replacement for the whole '../api' module: the fake scoring endpoints,
 * a signed-out Client (so Lane TV publishing and "next on this lane" stay
 * quiet), and a no-op stub for every other call.
 */
export function fakeApiModule() {
  return {
    ...fakeScoringApi.endpoints,
    apiErrorMessage: (_e: unknown, fallback: string) => fallback,
    errorStatus: () => undefined,
    errorDetail: () => undefined,
    lockMatch: vi.fn(async (matchId: string) => ({ match_id: matchId, is_locked: true })),
    unlockMatch: vi.fn(async (matchId: string) => ({ match_id: matchId, is_locked: false })),
    isSignedIn: () => false,
    publishLane: vi.fn(async () => {}),
    clearLane: vi.fn(async () => {}),
    getLaneState: vi.fn(async () => ({ next: null })),
  }
}
