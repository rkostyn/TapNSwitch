// An in-memory stand-in for the scoring endpoints of '../api' (Rounds,
// Throws, finishing a Match), so composables and components run their real
// sync code against something that behaves like the server.
//
// Use it from a spec with vi.mock (paths relative to the spec):
//
//   import { fakeScoringApi } from '<path>/__tests__/fakeScoringApi'
//   vi.mock('<path>/api', async () => (await import('<path>/__tests__/fakeScoringApi')).fakeApiModule())
//   beforeEach(() => fakeScoringApi.reset())
//
// Then read what was saved (fakeScoringApi.throws, .rounds), seed a Match
// before loading it (seedRound, seedThrow), or make the next call to an
// endpoint fail (failNext('submitThrow')).

import { vi } from 'vitest'
import type { ApiRound, ApiThrow } from '../api'

type Endpoint = 'startRound' | 'getRoundsByMatch' | 'submitThrow' | 'getThrows' | 'deleteThrow' | 'finishMatch'

function createFakeScoringApi() {
  let rounds: ApiRound[] = []
  let throws: ApiThrow[] = []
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
      playerId: string; roundId: string; matchId: string; eventId?: string | null
      points: number; isDrop?: boolean; clutchCalled?: boolean
    }): Promise<string> => {
      const err = failure('submitThrow')
      if (err) throw err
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
    finishMatch: vi.fn(async (matchId: string) => {
      const err = failure('finishMatch')
      if (err) throw err
      finished.push(matchId)
      return { match_id: matchId, is_finished: true }
    }),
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
    seedRound,
    seedThrow,
    /** Make the next `times` calls to `name` reject. */
    failNext(name: Endpoint, times = 1) {
      failures[name] = (failures[name] ?? 0) + times
    },
    reset() {
      rounds = []
      throws = []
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
