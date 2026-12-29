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
// seed a Match before loading it (seedRound, seedThrow, seedFinished), make the next call to
// an endpoint fail (failNext('submitThrow')), refuse it with the server's
// status and message (refuseNext('editThrow', 409, message)), refuse it as
// the server does a Client that doesn't hold the Match's Lock
// (refuseNextAsNotHolder('submitThrow', 'ipad-two')), or let it land but lose
// its answer, as on venue Wi-Fi (loseNextResponse('submitThrow')).
//
// Like the server, a client-minted throw_id or round_id (or a Round's Match
// and sequence) already stored returns what is stored instead of a twin.

import { vi } from 'vitest'
import type { ApiRound, ApiThrow, ApiTieBreakerAttempt } from '../api'

type Endpoint =
  'startRound' | 'getRoundsByMatch' | 'submitThrow' | 'editThrow' | 'getThrows' | 'deleteThrow' | 'finishMatch' | 'getMatch'
  | 'reopenMatch' | 'editTieBreakerThrow'

/** A failed request, with the HTTP status the server answered (if any). */
export class FakeApiError extends Error {
  /**
   * `detail`: the message the server sent back, if any. `lockedBy`: set on a
   * refusal for not holding the Match's Lock, naming who does (null: no one).
   */
  constructor(message: string, readonly status?: number, readonly detail?: string, readonly lockedBy?: string | null) {
    super(message)
  }
}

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
      if (t1.clutch_called && t2.clutch_called) missed = 0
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
  // Matches finished now, as the server has them
  let finishedNow = new Set<string>()
  let failures: Partial<Record<Endpoint, number>> = {}
  let refusals: Partial<Record<Endpoint, FakeApiError>> = {}
  let lost: Partial<Record<Endpoint, number>> = {}
  let reopensOnEdit = false
  let ids = 0
  const nextId = (prefix: string) => `${prefix}-${++ids}`

  // A rejected promise for the next `failNext` call to `name`, if any
  function failure(name: Endpoint): Error | null {
    const refusal = refusals[name]
    if (refusal) {
      delete refusals[name]
      return refusal
    }
    const left = failures[name] ?? 0
    if (!left) return null
    failures[name] = left - 1
    return new FakeApiError(`fake ${name} failed`)
  }

  // The answer to a request that landed, unless `loseNextResponse` dropped it
  function answer<T>(name: Endpoint, value: T): T {
    const left = lost[name] ?? 0
    if (!left) return value
    lost[name] = left - 1
    throw new FakeApiError(`fake ${name} answer lost`)
  }

  const endpoints = {
    startRound: vi.fn(async (matchId: string, player1Id: string, player2Id: string, sequence: number, roundId?: string): Promise<ApiRound> => {
      const err = failure('startRound')
      if (err) throw err
      const existing = rounds.find(r => (roundId && r.round_id === roundId) || (r.match_id === matchId && r.sequence === sequence))
      if (existing) return answer('startRound', existing)
      const round = {
        round_id: roundId ?? nextId('round'), match_id: matchId, player_1_id: player1Id, player_2_id: player2Id,
        sequence, timestamp: new Date().toISOString(),
      }
      rounds.push(round)
      return answer('startRound', round)
    }),
    getRoundsByMatch: vi.fn(async (matchId: string): Promise<ApiRound[]> => {
      const err = failure('getRoundsByMatch')
      if (err) throw err
      return rounds.filter(r => r.match_id === matchId)
    }),
    submitThrow: vi.fn(async (input: {
      throwId?: string; playerId: string; roundId?: string; tieBreakerAttempt?: number; matchId: string
      eventId?: string | null
      points: number; isDrop?: boolean; clutchCalled?: boolean
    }): Promise<string> => {
      const err = failure('submitThrow')
      if (err) throw err
      if (input.tieBreakerAttempt) return answer('submitThrow', addTieBreakerThrow(input.matchId, input.tieBreakerAttempt, input))
      if (!input.roundId) throw new FakeApiError('fake submitThrow: a Throw needs a roundId or a tieBreakerAttempt', 422)
      const existing = input.throwId ? throws.find(t => t.throw_id === input.throwId) : undefined
      if (existing) return answer('submitThrow', existing.throw_id)
      const t = seedThrow({
        player_id: input.playerId, round_id: input.roundId, match_id: input.matchId, event_id: input.eventId ?? null,
        points: input.points, is_drop: input.isDrop ?? false, clutch_called: input.clutchCalled ?? false,
      }, input.throwId)
      return answer('submitThrow', t.throw_id)
    }),
    editThrow: vi.fn(async (throwId: string, edit: { points: number; isDrop?: boolean; clutchCalled?: boolean }): Promise<ApiThrow> => {
      const err = failure('editThrow')
      if (err) throw err
      const stored = throws.find(t => t.throw_id === throwId)
      if (!stored) throw new FakeApiError('Throw not found', 404)
      Object.assign(stored, { points: edit.points, is_drop: edit.isDrop ?? false, clutch_called: edit.clutchCalled ?? false })
      if (reopensOnEdit) finishedNow.delete(stored.match_id)
      reopensOnEdit = false
      return answer('editThrow', { ...stored })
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
      answer('deleteThrow', undefined)
    }),
    getMatch: vi.fn(async (matchId: string) => {
      const err = failure('getMatch')
      if (err) throw err
      return { match_id: matchId, tie_breaker: tieBreakers[matchId] ?? [], is_finished: finishedNow.has(matchId) }
    }),
    reopenMatch: vi.fn(async (matchId: string) => {
      const err = failure('reopenMatch')
      if (err) throw err
      finishedNow.delete(matchId)
      return { match_id: matchId, is_finished: false }
    }),
    editTieBreakerThrow: vi.fn(async (matchId: string, throwId: string, edit: { points: number; isDrop?: boolean; clutchCalled?: boolean }) => {
      const err = failure('editTieBreakerThrow')
      if (err) throw err
      const attempts = tieBreakers[matchId] ?? []
      const stored = attempts[attempts.length - 1]?.throws.find(t => t.throw_id === throwId)
      if (!stored) throw new FakeApiError(`fake editTieBreakerThrow: no Throw ${throwId} in the latest attempt`, 409)
      Object.assign(stored, { points: edit.points, is_drop: edit.isDrop ?? false, clutch_called: edit.clutchCalled ?? false })
      return answer('editTieBreakerThrow', { match_id: matchId, tie_breaker: attempts })
    }),
    finishMatch: vi.fn(async (matchId: string) => {
      const err = failure('finishMatch')
      if (err) throw err
      finished.push(matchId)
      finishedNow.add(matchId)
      return { match_id: matchId, is_finished: true }
    }),
  }

  // Like the API: a Throw goes into the current attempt, or opens the next one
  // once the current one is thrown and level; anything else is refused
  function addTieBreakerThrow(
    matchId: string, attempt: number,
    input: { throwId?: string; playerId: string; points: number; isDrop?: boolean; clutchCalled?: boolean },
  ): string {
    const attempts = (tieBreakers[matchId] ??= [])
    // A retried Throw already stored
    if (attempts.some(a => a.throws.some(t => t.throw_id === input.throwId))) return input.throwId!
    const current = attempts[attempts.length - 1]
    const thrown = { throw_id: input.throwId ?? nextId('throw'), timestamp: new Date(Date.UTC(2026, 0, 1) + ids * 1000).toISOString(),
      player_id: input.playerId, points: input.points, clutch_called: !!input.clutchCalled, is_drop: !!input.isDrop }
    if (attempt === attempts.length + 1) {
      if (current && (current.throws.length < 2 || current.throws[0]!.points !== current.throws[1]!.points)) {
        throw new FakeApiError(`fake submitThrow: attempt ${attempts.length} is not thrown and level`, 409)
      }
      attempts.push({ phase: nextPhase(attempts), throws: [thrown] })
    } else if (attempt === attempts.length && current && !current.throws.some(t => t.player_id === input.playerId)) {
      current.throws.push(thrown)
    } else {
      throw new FakeApiError(`fake submitThrow: no Throw by ${input.playerId} in Tie Breaker attempt ${attempt}`, 409)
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
  function seedThrow(t: Omit<ApiThrow, 'throw_id' | 'timestamp'>, throwId?: string): ApiThrow {
    // Strictly increasing timestamps keep the Throws in the order they were made
    const stored = { ...t, throw_id: throwId ?? nextId('throw'), timestamp: new Date(Date.UTC(2026, 0, 1) + ids * 1000).toISOString() }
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
    /** Have the server hold a Match as finished. */
    seedFinished(matchId: string) {
      finishedNow.add(matchId)
    },
    /** The next edit leaves its finished Match needing a Tie Breaker: the server Reopens it. */
    reopenOnNextEdit() {
      reopensOnEdit = true
    },
    /** Make the next `times` calls to `name` reject. */
    failNext(name: Endpoint, times = 1) {
      failures[name] = (failures[name] ?? 0) + times
    },
    /** Refuse the next call to `name` as the server would: nothing is stored, and it answers `status` with `detail`. */
    refuseNext(name: Endpoint, status: number, detail: string) {
      refusals[name] = new FakeApiError(`fake ${name} refused`, status, detail)
    },
    /** Refuse the next call to `name` as the server does a Client that doesn't hold the Match's Lock (423). */
    refuseNextAsNotHolder(name: Endpoint, lockedBy: string | null) {
      refusals[name] = new FakeApiError(`fake ${name} refused`, 423, 'Match is locked by another device', lockedBy) // glossary-ok: the API's message
    },
    /** Let calls to `name` succeed again, however many `failNext` had left. */
    stopFailing(name: Endpoint) {
      failures[name] = 0
    },
    /** Let the next `times` calls to `name` land, then fail as if the answer was lost. */
    loseNextResponse(name: Endpoint, times = 1) {
      lost[name] = (lost[name] ?? 0) + times
    },
    reset() {
      rounds = []
      throws = []
      tieBreakers = {}
      finished = []
      finishedNow = new Set()
      failures = {}
      refusals = {}
      lost = {}
      reopensOnEdit = false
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
    apiErrorMessage: (e: unknown, fallback: string) => (e instanceof FakeApiError && e.detail) || fallback,
    errorStatus: (e: unknown) => (e instanceof FakeApiError ? e.status : undefined),
    errorDetail: (e: unknown) => {
      if (!(e instanceof FakeApiError)) return undefined
      return e.lockedBy !== undefined ? { message: e.detail, locked_by: e.lockedBy } : e.detail
    },
    lockMatch: vi.fn(async (matchId: string) => ({ match_id: matchId, is_locked: true })),
    unlockMatch: vi.fn(async (matchId: string) => ({ match_id: matchId, is_locked: false })),
    isSignedIn: () => false,
    publishLane: vi.fn(async () => {}),
    clearLane: vi.fn(async () => {}),
    getLaneState: vi.fn(async () => ({ next: null })),
  }
}
