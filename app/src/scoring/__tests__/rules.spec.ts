import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import type { ApiThrow } from '../../api'
import {
  DEFAULT_MATCH_OPTIONS,
  RULESETS,
  RULESET_CHOICES,
  clutchScoresText,
  rulesetOrDefault,
  rulesetTag,
  THROWS,
  countRoundWins,
  emptyRound,
  gameOutcome,
  ghostAnswers,
  isClutchAvailable,
  isGameOver,
  isPadDisabled,
  isTiebreakThrowEditable,
  maxStillToScore,
  isOutOfReach,
  isRoundComplete,
  isRoundOver,
  isTiebreakActive,
  newTiebreak,
  outcome,
  placeScore,
  recordTiebreakThrow,
  replaceTiebreakThrow,
  resolveTiebreakAttempt,
  restoreMatch,
  roundRows,
  roundTotal,
  roundsSoFar,
  sidesSwapped,
  throwCount,
  restoreTiebreak,
  tiebreakThrown,
  type PadState,
  type RoundScores,
  type Slot,
  type Tiebreak,
} from '../rules'

/** Slots from point values; null = not thrown yet. */
const s = (...values: (number | null)[]): Slot[] => values.map(v => (v === null ? null : { value: v }))
const round = (a: (number | null)[], b: (number | null)[]): RoundScores => ({ scores1: s(...a), scores2: s(...b) })
const full = (total1: number, total2: number) =>
  // A complete round with the given totals (one non-zero throw each, rest 0)
  round([total1, 0, 0, 0, 0], [total2, 0, 0, 0, 0])

describe('round totals', () => {
  it('sums thrown slots and ignores empty ones', () => {
    expect(roundTotal(s(5, 3, null, 1, 0))).toBe(9)
    expect(roundTotal(emptyRound())).toBe(0)
  })

  it('counts drops and clutch scores by their value', () => {
    expect(roundTotal([{ value: 0, drop: true }, { value: 7, clutch: true }, null, null, null])).toBe(7)
  })

  it('counts throws', () => {
    expect(throwCount(s(0, null, 3, null, null))).toBe(2)
  })

  it('a round is complete only when both players have all five throws', () => {
    expect(THROWS).toBe(5)
    expect(isRoundComplete(s(1, 1, 1, 1, 1), s(1, 1, 1, 1, 1))).toBe(true)
    expect(isRoundComplete(s(1, 1, 1, 1, 1), s(1, 1, 1, 1, null))).toBe(false)
  })
})

describe('round and match outcome', () => {
  it('a level round counts for neither player', () => {
    expect(outcome(10, 10)).toBe('tie')
    expect(countRoundWins([full(10, 10), full(12, 3), full(3, 12), full(1, 0)])).toEqual({ p1: 2, p2: 1 })
  })

  it('counts the live round only once it is complete', () => {
    const done = [full(5, 0)]
    expect(roundsSoFar(done, round([5, 0, 0, 0, null], [0, 0, 0, 0, 0]))).toHaveLength(1)
    expect(roundsSoFar(done, full(0, 5))).toHaveLength(2)
  })

  it('ends only after the last configured round', () => {
    // Round 3 of 3 complete
    expect(isGameOver(true, 3, 3)).toBe(true)
    // Round 2 of 3 complete: play on, even with a 2-0 lead
    expect(isGameOver(true, 2, 3)).toBe(false)
    // Last round still being thrown
    expect(isGameOver(false, 3, 3)).toBe(false)
  })

  it('a 1-1 draw over two rounds is a tie that needs a tie breaker', () => {
    const wins = countRoundWins(roundsSoFar([full(5, 0)], full(0, 5)))
    expect(wins).toEqual({ p1: 1, p2: 1 })
    expect(isGameOver(true, 2, 2)).toBe(true)
    expect(outcome(wins.p1, wins.p2)).toBe('tie')
  })

  it('all rounds level is a tie too', () => {
    const wins = countRoundWins([full(3, 3), full(3, 3), full(3, 3)])
    expect(outcome(wins.p1, wins.p2)).toBe('tie')
  })
})

describe('results table rows', () => {
  it('shows completed, live and pending rounds', () => {
    const rows = roundRows([full(10, 4)], round([3, null, null, null, null], [1, null, null, null, null]), 2, 3)
    expect(rows).toEqual([
      { round: 1, t1: 10, t2: 4, status: 'p1' },
      { round: 2, t1: 3, t2: 1, status: 'in-progress' },
      { round: 3, t1: null, t2: null, status: 'pending' },
    ])
  })

  it('marks the live round with its result once complete', () => {
    const rows = roundRows([], full(2, 2), 1, 1)
    expect(rows).toEqual([{ round: 1, t1: 2, t2: 2, status: 'tie' }])
  })
})

describe('sides', () => {
  it('swap every round but not in the tie breaker', () => {
    expect(sidesSwapped(1, false)).toBe(false)
    expect(sidesSwapped(2, false)).toBe(true)
    expect(sidesSwapped(3, false)).toBe(false)
    expect(sidesSwapped(2, true)).toBe(false)
  })
})

describe('placing a score', () => {
  it('fills the first empty slot', () => {
    const slots = s(3, null, null, null, null)
    expect(placeScore(slots, { value: 5 }, null)).toEqual({ index: 1, previous: null })
    expect(slots[1]).toEqual({ value: 5 })
  })

  it('replaces a selected slot and returns what was there', () => {
    const slots = s(3, 1, null, null, null)
    const result = placeScore(slots, { value: 0, drop: true }, 0)
    expect(result).toEqual({ index: 0, previous: { value: 3 } })
    expect(slots[0]).toEqual({ value: 0, drop: true })
  })

  it('refuses when the round is full', () => {
    const slots = s(1, 1, 1, 1, 1)
    expect(placeScore(slots, { value: 5 }, null)).toBeNull()
  })
})

describe('scoring pads', () => {
  const base: PadState = { ghostSide: null, selected: null, reviewing: false, roundOver: false, tiebreak: null, throws1: 0, throws2: 0 }

  it('alternate throws: the side that is ahead waits', () => {
    expect(isPadDisabled(1, base)).toBe(false)
    expect(isPadDisabled(2, base)).toBe(false)
    expect(isPadDisabled(1, { ...base, throws1: 1 })).toBe(true)
    expect(isPadDisabled(2, { ...base, throws1: 1 })).toBe(false)
    expect(isPadDisabled(2, { ...base, throws2: 3, throws1: 2 })).toBe(true)
  })

  it('the ghost side is always disabled, even when selected', () => {
    expect(isPadDisabled(2, { ...base, ghostSide: 2, selected: { player: 2, index: 0 } })).toBe(true)
  })

  it('editing a selected score or reviewing a past round ignores turn order', () => {
    expect(isPadDisabled(1, { ...base, throws1: 3, throws2: 2, selected: { player: 1, index: 0 } })).toBe(false)
    expect(isPadDisabled(1, { ...base, throws1: 3, throws2: 2, reviewing: true })).toBe(false)
  })

  it('a Round that is over takes no new Throw, only edits', () => {
    const over = { ...base, roundOver: true, throws1: 5, throws2: 3 }
    expect(isPadDisabled(1, over)).toBe(true)
    expect(isPadDisabled(2, over)).toBe(true)
    expect(isPadDisabled(2, { ...over, reviewing: true })).toBe(true)
    expect(isPadDisabled(2, { ...over, selected: { player: 2, index: 0 } })).toBe(false)
  })

  it('in a tie breaker a side locks once it has thrown this attempt', () => {
    const tb = newTiebreak()
    tb.s1[0] = { value: 5 }
    expect(isPadDisabled(1, { ...base, tiebreak: tb })).toBe(true)
    expect(isPadDisabled(2, { ...base, tiebreak: tb })).toBe(false)
  })

  it('clutch is available on the final (fifth) throw', () => {
    expect(isClutchAvailable(1, { ...base, throws1: 3 })).toBe(false)
    expect(isClutchAvailable(1, { ...base, throws1: 4 })).toBe(true)
    expect(isClutchAvailable(2, { ...base, throws1: 4, throws2: 3 })).toBe(false)
  })

  it('clutch stays available when replacing the final throw', () => {
    expect(isClutchAvailable(1, { ...base, throws1: 5, selected: { player: 1, index: 4 } })).toBe(true)
    expect(isClutchAvailable(1, { ...base, throws1: 5, selected: { player: 1, index: 3 } })).toBe(false)
  })

  it('reviewing a past round offers clutch only when re-entering a Player\u2019s last axe', () => {
    expect(isClutchAvailable(1, { ...base, reviewing: true, selected: { player: 1, index: 4 } })).toBe(true)
    expect(isClutchAvailable(1, { ...base, reviewing: true, selected: { player: 1, index: 2 } })).toBe(false)
    expect(isClutchAvailable(2, { ...base, reviewing: true, selected: { player: 1, index: 4 } })).toBe(false)
    expect(isClutchAvailable(1, { ...base, reviewing: true })).toBe(false)
  })

  it('in a tie breaker clutch follows the phase', () => {
    const tb = newTiebreak()
    expect(isClutchAvailable(1, { ...base, tiebreak: tb, throws1: 4 })).toBe(false)
    tb.phase = 'clutch'
    expect(isClutchAvailable(1, { ...base, tiebreak: tb })).toBe(true)
  })

  it('a decided tie breaker no longer gates the pads', () => {
    const tb: Tiebreak = { ...newTiebreak(), winner: 1 }
    expect(isPadDisabled(1, { ...base, tiebreak: tb, throws1: 1 })).toBe(true) // back to turn order
    expect(isClutchAvailable(1, { ...base, tiebreak: tb, throws1: 4 })).toBe(true)
  })
})

describe('the Ghost answers', () => {
  it('fills the Ghost\'s 0 into the slot matching the Player\'s throw', () => {
    const live = round([5, 3, null, null, null], [0, null, null, null, null])
    expect(ghostAnswers(2, { round: live, index: 1 })).toEqual({ value: 0 })
    expect(live.scores2).toEqual(s(0, 0, null, null, null))
    expect(live.scores1).toEqual(s(5, 3, null, null, null))
  })

  it('answers on either side', () => {
    const live = round([null, null, null, null, null], [4, null, null, null, null])
    ghostAnswers(1, { round: live, index: 0 })
    expect(live.scores1).toEqual(s(0, null, null, null, null))
  })

  it('leaves a slot the Ghost has already thrown alone', () => {
    const live = round([2, null, null, null, null], [0, null, null, null, null])
    expect(ghostAnswers(2, { round: live, index: 0 })).toBeNull()
    expect(live.scores2).toEqual(s(0, null, null, null, null))
  })

  it('in a Tie Breaker, records the Ghost\'s 0 in the current attempt', () => {
    const tb = newTiebreak()
    recordTiebreakThrow(tb, 1, { value: 3 })
    expect(ghostAnswers(2, { tiebreak: tb })).toEqual({ value: 0 })
    expect(tb.s2).toEqual(s(0))
    expect(ghostAnswers(2, { tiebreak: tb })).toBeNull()
  })

  it('a Player hit then settles the Tie Breaker for the Player', () => {
    const tb = newTiebreak()
    recordTiebreakThrow(tb, 1, { value: 1 })
    ghostAnswers(2, { tiebreak: tb })
    expect(resolveTiebreakAttempt(tb)).toBe('decided')
    expect(tb.winner).toBe(1)
  })

  it('a Player miss opens a new attempt, still at bulls, and the Ghost answers that one too', () => {
    const tb = newTiebreak()
    recordTiebreakThrow(tb, 2, { value: 0 })
    ghostAnswers(1, { tiebreak: tb })
    expect(resolveTiebreakAttempt(tb)).toBe('next')
    expect(tb.phase).toBe('bull')
    expect(tb.s1).toEqual(s(0, null))

    recordTiebreakThrow(tb, 2, { value: 5 })
    ghostAnswers(1, { tiebreak: tb })
    expect(tb.s1).toEqual(s(0, 0))
    expect(resolveTiebreakAttempt(tb)).toBe('decided')
    expect(tb.winner).toBe(2)
  })
})

describe('tie breaker', () => {
  /** A Throw of `value`; a 7 is a called Clutch. */
  const thrown = (value: number) => (value === 7 ? { value, clutch: true } : { value })

  /** Throw one attempt for both sides and resolve it. */
  function attempt(tb: Tiebreak, v1: number, v2: number) {
    expect(recordTiebreakThrow(tb, 1, thrown(v1))).toBe(true)
    expect(resolveTiebreakAttempt(tb)).toBe('pending')
    expect(recordTiebreakThrow(tb, 2, thrown(v2))).toBe(true)
    return resolveTiebreakAttempt(tb)
  }

  it('starts at bulls with one open attempt', () => {
    const tb = newTiebreak()
    expect(tb).toEqual({ phase: 'bull', s1: [null], s2: [null], missedClutchRounds: 0, winner: null })
    expect(isTiebreakActive(tb)).toBe(true)
  })

  it('the higher throw wins', () => {
    const tb = newTiebreak()
    expect(attempt(tb, 3, 5)).toBe('decided')
    expect(tb.winner).toBe(2)
    expect(isTiebreakActive(tb)).toBe(false)
  })

  it('accepts one throw per side per attempt, and nothing once decided', () => {
    const tb = newTiebreak()
    expect(recordTiebreakThrow(tb, 1, { value: 5 })).toBe(true)
    expect(tiebreakThrown(tb, 1)).toBe(true)
    expect(tiebreakThrown(tb, 2)).toBe(false)
    expect(recordTiebreakThrow(tb, 1, { value: 3 })).toBe(false)
    expect(tb.s1).toEqual([{ value: 5 }])
    recordTiebreakThrow(tb, 2, { value: 1 })
    resolveTiebreakAttempt(tb)
    expect(recordTiebreakThrow(tb, 1, { value: 5 })).toBe(false)
  })

  it('level non-bulls stay at bulls and open the next attempt', () => {
    const tb = newTiebreak()
    expect(attempt(tb, 3, 3)).toBe('next')
    expect(tb.phase).toBe('bull')
    expect(tb.s1).toHaveLength(2)
    expect(tb.s1[1]).toBeNull()
  })

  it('both sticking bulls goes up to clutch', () => {
    const tb = newTiebreak()
    expect(attempt(tb, 5, 5)).toBe('next')
    expect(tb.phase).toBe('clutch')
  })

  it('both landing clutch stays at clutch and resets the miss count', () => {
    const tb = newTiebreak()
    attempt(tb, 5, 5)
    attempt(tb, 0, 0)
    expect(tb.missedClutchRounds).toBe(1)
    attempt(tb, 7, 7)
    expect(tb.phase).toBe('clutch')
    expect(tb.missedClutchRounds).toBe(0)
  })

  it('level plain Throws above 0 at clutch leave the miss count as it is', () => {
    const tb = newTiebreak()
    attempt(tb, 5, 5)
    attempt(tb, 0, 0)
    attempt(tb, 0, 0)
    attempt(tb, 5, 5)
    expect(tb.phase).toBe('clutch')
    expect(tb.missedClutchRounds).toBe(2)
    attempt(tb, 0, 0)
    expect(tb.phase).toBe('bull')
  })

  it('three both-missed clutch attempts in a row drop back to bulls', () => {
    const tb = newTiebreak()
    attempt(tb, 5, 5)
    attempt(tb, 0, 0)
    attempt(tb, 0, 0)
    expect(tb.phase).toBe('clutch')
    attempt(tb, 0, 0)
    expect(tb.phase).toBe('bull')
    expect(tb.missedClutchRounds).toBe(0)
    // ...and both bulls again goes back up
    attempt(tb, 5, 5)
    expect(tb.phase).toBe('clutch')
  })

  it('a clutch hit against a miss wins', () => {
    const tb = newTiebreak()
    attempt(tb, 5, 5)
    expect(attempt(tb, 0, 7)).toBe('decided')
    expect(tb.winner).toBe(2)
    expect(tb.s1).toHaveLength(2) // no further attempt opened
  })
})

describe('correcting a Tie Breaker Throw', () => {
  /** Attempts of [Player 1, Player 2] scores, thrown in turn; a 7 is a called Clutch. */
  function thrownAttempts(...attempts: Array<[number, number | null]>): Tiebreak {
    const tb = newTiebreak()
    for (const [v1, v2] of attempts) {
      recordTiebreakThrow(tb, 1, { value: v1, clutch: v1 === 7 })
      if (v2 !== null) recordTiebreakThrow(tb, 2, { value: v2, clutch: v2 === 7 })
      resolveTiebreakAttempt(tb)
    }
    return tb
  }

  it('only Throws of the latest attempt that has one can be edited', () => {
    const tb = thrownAttempts([5, 5], [0, 0])
    expect(isTiebreakThrowEditable(tb, 1, 0)).toBe(false)
    expect(isTiebreakThrowEditable(tb, 1, 1)).toBe(true)
    expect(isTiebreakThrowEditable(tb, 1, 2)).toBe(false) // not thrown yet
    recordTiebreakThrow(tb, 1, { value: 0 })
    expect(isTiebreakThrowEditable(tb, 2, 1)).toBe(false)
    expect(isTiebreakThrowEditable(tb, 1, 2)).toBe(true)
    expect(isTiebreakThrowEditable(tb, 2, 2)).toBe(false)
  })

  it('an edit of the deciding attempt can change the winner', () => {
    const tb = thrownAttempts([5, 3])
    expect(replaceTiebreakThrow(tb, 1, { value: 1 })).toMatchObject({ value: 5 })
    expect(tb.winner).toBe(2)
    expect(tb.s1).toEqual([{ value: 1 }])
  })

  it('an edit that levels the deciding attempt opens the next one, in its phase', () => {
    const tb = thrownAttempts([5, 3])
    replaceTiebreakThrow(tb, 2, { value: 5 })
    expect(tb.winner).toBeNull()
    expect(tb.phase).toBe('clutch')
    expect(tb.s1).toHaveLength(2)
    expect(tb.s2[1]).toBeNull()
  })

  it('an edit that splits a level attempt decides it and takes back the next one', () => {
    const tb = thrownAttempts([5, 5])
    replaceTiebreakThrow(tb, 2, { value: 3 })
    expect(tb.winner).toBe(1)
    expect(tb.phase).toBe('bull')
    expect(tb.s1).toHaveLength(1)
  })

  it('works the missed-Clutch count out again', () => {
    const tb = thrownAttempts([5, 5], [0, 0], [0, 0], [0, 0])
    expect(tb.phase).toBe('bull')
    replaceTiebreakThrow(tb, 1, { value: 7, clutch: true })
    expect(tb.winner).toBe(1)
    replaceTiebreakThrow(tb, 2, { value: 7, clutch: true })
    expect(tb.phase).toBe('clutch')
    expect(tb.missedClutchRounds).toBe(0)
  })

  it('offers Clutch by the phase the edited attempt was thrown in', () => {
    const pads: PadState = {
      ghostSide: null, selected: { player: 1, index: 0 }, reviewing: false, roundOver: true, tiebreak: thrownAttempts([5, 5]),
      throws1: 5, throws2: 5,
    }
    expect(isClutchAvailable(1, pads)).toBe(false) // the bull, though the next attempt is at clutch
    const missed = thrownAttempts([5, 5], [0, 0], [0, 0], [0, 0])
    expect(isClutchAvailable(1, { ...pads, tiebreak: missed, selected: { player: 1, index: 3 } })).toBe(true)
    const decided = thrownAttempts([5, 5], [7, 0])
    expect(isClutchAvailable(2, { ...pads, tiebreak: decided, selected: { player: 2, index: 1 } })).toBe(true)
    expect(isPadDisabled(2, { ...pads, tiebreak: decided, selected: { player: 2, index: 1 } })).toBe(false)
  })
})

describe('restoring the Tie Breaker from the server', () => {
  let ids = 0
  const tbThrow = (player_id: string, points: number, clutch_called = false) =>
    ({ throw_id: `t${++ids}`, timestamp: '2026-01-01T00:00:00Z', player_id, points, clutch_called, is_drop: false })
  const both = (phase: 'bull' | 'clutch', p1: number, p2: number) =>
    ({ phase, throws: [tbThrow('p1', p1, phase === 'clutch'), tbThrow('p2', p2, phase === 'clutch')] })

  it('is null when the Match has no Tie Breaker', () => {
    expect(restoreTiebreak([], 'p1', 'p2')).toBeNull()
  })

  it('restores the phase and the missed-clutch count, with the next attempt open', () => {
    const tb = restoreTiebreak([both('bull', 5, 5), both('clutch', 0, 0), both('clutch', 0, 0)], 'p1', 'p2')!
    expect(tb.phase).toBe('clutch')
    expect(tb.missedClutchRounds).toBe(2)
    expect(tb.winner).toBeNull()
    expect(tb.s1.map(s => s?.value ?? null)).toEqual([5, 0, 0, null])
    expect(tb.s1[1]).toMatchObject({ value: 0, clutch: true, throwId: expect.any(String) })
  })

  it('keeps a half-thrown attempt as the current one', () => {
    const tb = restoreTiebreak([both('bull', 5, 5), { phase: 'clutch', throws: [tbThrow('p2', 7, true)] }], 'p1', 'p2')!
    expect(tb.s1.map(s => s?.value ?? null)).toEqual([5, null])
    expect(tb.s2.map(s => s?.value ?? null)).toEqual([5, 7])
    expect(tiebreakThrown(tb, 2)).toBe(true)
    expect(tiebreakThrown(tb, 1)).toBe(false)
  })

  it('restores a decided Tie Breaker with its winner', () => {
    const tb = restoreTiebreak([both('bull', 3, 3), both('bull', 1, 5)], 'p1', 'p2')!
    expect(tb.winner).toBe(2)
    expect(tb.s1).toHaveLength(2)
  })

  it('goes back to bulls after three missed clutch attempts', () => {
    const tb = restoreTiebreak(
      [both('bull', 5, 5), both('clutch', 0, 0), both('clutch', 0, 0), both('clutch', 0, 0)], 'p1', 'p2',
    )!
    expect(tb.phase).toBe('bull')
    expect(tb.missedClutchRounds).toBe(0)
  })
})

describe('restoring a match from the server', () => {
  let clock = 0
  const t = (roundId: string, playerId: string, points: number, extra: Partial<ApiThrow> = {}): ApiThrow => ({
    throw_id: `t${++clock}`,
    timestamp: `2026-01-01T00:00:${String(clock).padStart(2, '0')}`,
    player_id: playerId,
    round_id: roundId,
    match_id: 'm',
    points,
    is_drop: false,
    ...extra,
  })
  const five = (roundId: string, playerId: string, points: number) =>
    Array.from({ length: 5 }, () => t(roundId, playerId, points))

  it('starts fresh with no rounds', () => {
    expect(restoreMatch({}, [], 'a', 'b', 3)).toEqual({
      completed: [],
      currentRound: 1,
      scores1: emptyRound(),
      scores2: emptyRound(),
    })
  })

  it('complete rounds become completed; the first incomplete one is live', () => {
    const throws = [...five('r1', 'a', 3), ...five('r1', 'b', 1), t('r2', 'a', 5), t('r2', 'b', 0, { is_drop: true })]
    const restored = restoreMatch({ 1: 'r1', 2: 'r2' }, throws, 'a', 'b', 3)
    expect(restored.completed).toHaveLength(1)
    expect(roundTotal(restored.completed[0]!.scores1)).toBe(15)
    expect(restored.currentRound).toBe(2)
    expect(restored.scores1[0]).toMatchObject({ value: 5, drop: false })
    expect(restored.scores2[0]).toMatchObject({ value: 0, drop: true })
    expect(restored.scores1[1]).toBeNull()
  })

  it('keeps the throw id so a restored throw can be replaced', () => {
    const throws = [t('r1', 'a', 3)]
    const restored = restoreMatch({ 1: 'r1' }, throws, 'a', 'b', 3)
    expect(restored.scores1[0]).toEqual({ value: 3, clutch: false, drop: false, throwId: throws[0]!.throw_id })
  })

  it('keeps a called Clutch', () => {
    const throws = [...five('r1', 'a', 1).slice(1), t('r1', 'a', 7, { clutch_called: true })]
    const restored = restoreMatch({ 1: 'r1' }, throws, 'a', 'b', 3)
    expect(restored.scores1.map(x => x?.clutch)).toEqual([false, false, false, false, true])
  })

  it('orders throws by timestamp, not arrival order', () => {
    const early = t('r1', 'a', 1)
    const late = t('r1', 'a', 5)
    const restored = restoreMatch({ 1: 'r1' }, [late, early], 'a', 'b', 3)
    expect(restored.scores1.map(x => x?.value ?? null)).toEqual([1, 5, null, null, null])
  })

  it('a round with no saved round is live even if later ones exist', () => {
    const restored = restoreMatch({ 2: 'r2' }, five('r2', 'a', 1), 'a', 'b', 3)
    expect(restored.currentRound).toBe(1)
    expect(restored.scores1).toEqual(emptyRound())
  })

  it('the last scheduled round stays live even when complete', () => {
    const throws = [...five('r1', 'a', 1), ...five('r1', 'b', 1), ...five('r2', 'a', 1), ...five('r2', 'b', 0)]
    const restored = restoreMatch({ 1: 'r1', 2: 'r2' }, throws, 'a', 'b', 2)
    expect(restored.completed).toHaveLength(1)
    expect(restored.currentRound).toBe(2)
    expect(isRoundComplete(restored.scores1, restored.scores2)).toBe(true)
  })

  it('ignores throws by other players, extra throws, and tie-break rounds', () => {
    const throws = [...five('r1', 'a', 1), t('r1', 'a', 5), t('r1', 'zed', 5), t('r3', 'a', 5)]
    const restored = restoreMatch({ 1: 'r1', 3: 'r3' }, throws, 'a', 'b', 2)
    expect(restored.currentRound).toBe(1)
    expect(roundTotal(restored.scores1)).toBe(5)
    expect(restored.scores2).toEqual(emptyRound())
  })
})

describe('scoring options', () => {
  const slots = (...values: Array<number | null>): Slot[] => values.map(v => (v === null ? null : { value: v }))
  const round = (a: number[], b: number[]) => ({ scores1: slots(...a), scores2: slots(...b) })

  it('out of reach: ends a round once the trailing side cannot catch up', () => {
    const outOfReach = { ...DEFAULT_MATCH_OPTIONS, outOfReach: true }
    // 4 axes left for p2: 5 + 5 + 5 + a clutch 7 = 22
    const p2 = slots(1, null, null, null, null)
    expect(maxStillToScore(p2)).toBe(22)
    expect(isOutOfReach(slots(5, 5, 5, 5, 4), p2)).toBe(true)   // 24 v at most 23
    expect(isOutOfReach(slots(5, 5, 5, 5, 3), p2)).toBe(false)  // 23 v 23: still a tie to play for
    expect(isRoundOver(slots(5, 5, 5, 5, 5), slots(0, null, null, null, null), outOfReach)).toBe(true)
    expect(isRoundOver(slots(5, 5, 5, 5, 5), slots(0, null, null, null, null), DEFAULT_MATCH_OPTIONS)).toBe(false)
    // Catchable with the clutch: stays open
    expect(isRoundOver(slots(5, 5, 5, 5, 5), slots(3, null, null, null, null), outOfReach)).toBe(false)
  })

  it('play all rounds off: a match ends once someone has won most rounds', () => {
    const shorter = { ...DEFAULT_MATCH_OPTIONS, playAllRounds: false }
    expect(isGameOver(true, 2, 3, { p1: 2, p2: 0 }, shorter)).toBe(true)
    expect(isGameOver(true, 2, 3, { p1: 1, p2: 1 }, shorter)).toBe(false)
    expect(isGameOver(true, 2, 3, { p1: 2, p2: 0 }, DEFAULT_MATCH_OPTIONS)).toBe(false)
    expect(isGameOver(true, 3, 3, { p1: 1, p2: 1 }, DEFAULT_MATCH_OPTIONS)).toBe(true)
  })

  it('tie breakers off: the higher total wins a match level on rounds', () => {
    const rounds = [round([5, 5, 5, 5, 5], [1, 1, 1, 1, 1]), round([1, 1, 1, 1, 1], [3, 3, 3, 3, 3])]
    expect(gameOutcome(rounds, DEFAULT_MATCH_OPTIONS)).toBe('tie')                       // the Tie Breaker decides
    expect(gameOutcome(rounds, { ...DEFAULT_MATCH_OPTIONS, tiebreakers: false })).toBe('p1')  // 30 v 20
    const level = [round([5, 5, 5, 5, 5], [4, 4, 4, 4, 4]), round([4, 4, 4, 4, 4], [5, 5, 5, 5, 5])]
    expect(gameOutcome(level, { ...DEFAULT_MATCH_OPTIONS, tiebreakers: false })).toBe('tie')
  })

  it('restores a match that ended early as finished on its last round played', () => {
    const shorter = { ...DEFAULT_MATCH_OPTIONS, playAllRounds: false }
    const ids = { 1: 'r1', 2: 'r2' }
    const throws = ['r1', 'r2'].flatMap((roundId, r) => [0, 1, 2, 3, 4].flatMap(i => [
      { throw_id: `${roundId}a${i}`, round_id: roundId, player_id: 'a', points: 5, match_id: 'm', timestamp: `2026-01-0${r + 1}T00:00:0${i}Z` },
      { throw_id: `${roundId}b${i}`, round_id: roundId, player_id: 'b', points: 1, match_id: 'm', timestamp: `2026-01-0${r + 1}T00:00:0${i}Z` },
    ]))
    const restored = restoreMatch(ids, throws as ApiThrow[], 'a', 'b', 3, shorter)
    expect(restored.currentRound).toBe(2)
    expect(restored.completed).toHaveLength(1)
    expect(restoreMatch(ids, throws as ApiThrow[], 'a', 'b', 3, DEFAULT_MATCH_OPTIONS).currentRound).toBe(3)
  })
})

describe('rulesets', () => {
  const sorted = (values: number[]) => [...values].sort((a, b) => a - b)

  it('IATF: a Throw scores 0, 1, 3 or 5, with a Drop button', () => {
    expect(sorted(RULESETS.iatf.scores)).toEqual([0, 1, 3, 5])
    expect(RULESETS.iatf.drop).toBe(true)
  })

  it('IATF: a called Clutch scores 0 or 7', () => {
    expect(sorted(RULESETS.iatf.clutchScores)).toEqual([0, 7])
  })

  it('IATF: the bull is 5', () => {
    expect(RULESETS.iatf.bull).toBe(5)
  })

  it('Urban: a Throw scores 0 to 5, with no Drop button', () => {
    expect(sorted(RULESETS.urban.scores)).toEqual([0, 1, 2, 3, 4, 5])
    expect(RULESETS.urban.drop).toBe(false)
  })

  it('Urban: a called Clutch scores 0, 6 or 7', () => {
    expect(sorted(RULESETS.urban.clutchScores)).toEqual([0, 6, 7])
  })

  it('Urban: the bull is 5', () => {
    expect(RULESETS.urban.bull).toBe(5)
  })

  it('Urban: the pad shows 2 and 1, 4 and 3, then 0 and 5, two to a row', () => {
    expect(RULESETS.urban.scores).toEqual([2, 1, 4, 3, 0, 5])
  })

  it('every Ruleset matches docs/rulesets.json, the scores the API checks too', () => {
    const path = fileURLToPath(new URL('../../../../docs/rulesets.json', import.meta.url))
    const expected = JSON.parse(readFileSync(path, 'utf8')).rulesets
    const actual = Object.fromEntries(Object.entries(RULESETS).map(([key, r]) => [
      key, { name: r.name, scores: sorted(r.scores), clutchScores: sorted(r.clutchScores), drop: r.drop, bull: r.bull },
    ]))
    expect(actual).toEqual(expected)
  })

  it('each Ruleset has a name for Staff', () => {
    expect(RULESETS.iatf.name).toBe('IATF')
    expect(RULESETS.urban.name).toBe('Urban')
  })

  it('only a Ruleset other than IATF gets a tag', () => {
    expect(rulesetTag('urban')).toBe('Urban')
    expect(rulesetTag('iatf')).toBe('')
    expect(rulesetTag(undefined)).toBe('')
    expect(rulesetTag(null)).toBe('')
  })

  it('a Match with no Ruleset scores as IATF', () => {
    expect(rulesetOrDefault(undefined)).toBe('iatf')
    expect(rulesetOrDefault(null)).toBe('iatf')
    expect(rulesetOrDefault('urban')).toBe('urban')
    expect(rulesetOrDefault('iatf')).toBe('iatf')
  })

  it('an unknown Ruleset from the server scores as IATF', () => {
    expect(rulesetOrDefault('darts')).toBe('iatf')
  })

  it('the dropdowns offer every Ruleset by name, IATF first', () => {
    expect(RULESET_CHOICES).toEqual([{ value: 'iatf', name: 'IATF' }, { value: 'urban', name: 'Urban' }])
  })

  it('names the called Clutch scores highest first', () => {
    expect(clutchScoresText('iatf')).toBe('7 or 0')
    expect(clutchScoresText('urban')).toBe('7, 6 or 0')
  })
})

describe('Urban tie breaker', () => {
  function attempt(tb: Tiebreak, v1: number, v2: number) {
    recordTiebreakThrow(tb, 1, { value: v1, clutch: v1 > 5 })
    recordTiebreakThrow(tb, 2, { value: v2, clutch: v2 > 5 })
    return resolveTiebreakAttempt(tb, 'urban')
  }

  it('both hitting 5 goes up to clutch', () => {
    const tb = newTiebreak()
    expect(attempt(tb, 5, 5)).toBe('next')
    expect(tb.phase).toBe('clutch')
  })

  it('level 4s stay at bulls', () => {
    const tb = newTiebreak()
    expect(attempt(tb, 4, 4)).toBe('next')
    expect(tb.phase).toBe('bull')
  })

  it('in the clutch phase a 7 beats a 6', () => {
    const tb = newTiebreak()
    attempt(tb, 5, 5)
    expect(attempt(tb, 6, 7)).toBe('decided')
    expect(tb.winner).toBe(2)
  })

  it('both landing a 6 stays at clutch', () => {
    const tb = newTiebreak()
    attempt(tb, 5, 5)
    attempt(tb, 0, 0)
    expect(attempt(tb, 6, 6)).toBe('next')
    expect(tb.phase).toBe('clutch')
    expect(tb.missedClutchRounds).toBe(0)
  })

  it('three both-missed clutch attempts in a row drop back to bulls', () => {
    const tb = newTiebreak()
    attempt(tb, 5, 5)
    attempt(tb, 0, 0)
    attempt(tb, 0, 0)
    expect(tb.phase).toBe('clutch')
    attempt(tb, 0, 0)
    expect(tb.phase).toBe('bull')
  })
})

describe('Out of Reach under each Ruleset', () => {
  const outOfReach = { ...DEFAULT_MATCH_OPTIONS, outOfReach: true }
  const cases: Array<[(number | null)[], (number | null)[]]> = [
    [[5, 5, 5, 5, 4], [1, null, null, null, null]],
    [[5, 5, 5, 5, 3], [1, null, null, null, null]],
    [[5, 5, 5, 5, 5], [0, null, null, null, null]],
    [[5, 5, 5, 5, 5], [3, null, null, null, null]],
    [[4, 4, 4, 4, null], [0, 0, 0, null, null]],
    [[2, 2, null, null, null], [0, 0, null, null, null]],
  ]

  it('gives the same results under IATF and Urban', () => {
    for (const [a, b] of cases) {
      const iatf = isRoundOver(s(...a), s(...b), outOfReach, 'iatf')
      expect(isRoundOver(s(...a), s(...b), outOfReach, 'urban')).toBe(iatf)
      expect(maxStillToScore(s(...b), 'urban')).toBe(maxStillToScore(s(...b), 'iatf'))
    }
  })

  it('a side with 4 axes left can still add 22 under Urban', () => {
    expect(maxStillToScore(s(1, null, null, null, null), 'urban')).toBe(22)
  })
})
