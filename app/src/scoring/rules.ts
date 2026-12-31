// Pure scoring rules for one match: round and match totals, best-of clinching,
// turn order, clutch availability, the sudden-death tie breaker, and rebuilding
// a match (its Rounds and its Tie Breaker) from what the server saved. No Vue,
// no network.
//
// Player numbers (1/2) are fixed for the match; which side of the screen a
// player is on is a view concern (see `sidesSwapped`).

import type { ApiThrow, ApiTieBreakerAttempt } from '../api'
import type { PlayerSide, RoundScores, ScoreEntry, Slot } from './types'

export type { PlayerSide, RoundScores, ScoreEntry, ScorePayload, Slot } from './types'

/** Throws per player per regular round. */
export const THROWS = 5
/** Consecutive both-missed clutch attempts before the tie breaker drops back to bulls. */
export const MISSED_CLUTCH_LIMIT = 3

// --- Rulesets ------------------------------------------------------------------
// A Ruleset is the scores a Throw can earn. The scoring pad builds its buttons
// from the description; Out of Reach and the Tie Breaker read it too.

export type Ruleset = 'iatf' | 'urban'

export interface RulesetDescription {
  /** What Staff see: the dropdowns and the tag on the scoring screen. */
  name: string
  /** The scores a normal Throw can earn, in the order the pad shows them. */
  scores: number[]
  /** The scores a called Clutch can earn, in the order the pad shows them. */
  clutchScores: number[]
  /** The pad has a Drop button (a dropped axe scores 0, recorded as a drop). */
  drop: boolean
  /** A bullseye: both sides sticking one in the Tie Breaker unlocks clutch. */
  bull: number
}

// The API checks every Throw against the same scores (api/app/models/ruleset.py);
// both sides are tested against docs/rulesets.json
export const RULESETS: Record<Ruleset, RulesetDescription> = {
  iatf: { name: 'IATF', scores: [3, 1, 0, 5], clutchScores: [0, 7], drop: true, bull: 5 },
  // A dropped axe is scored as 0: Urban has no Drop button
  urban: { name: 'Urban', scores: [2, 1, 4, 3, 0, 5], clutchScores: [0, 6, 7], drop: false, bull: 5 },
}

export const DEFAULT_RULESET: Ruleset = 'iatf'

/** The Ruleset a Match is scored on: IATF when it has none (or one this Client doesn't know). */
export function rulesetOrDefault(value: string | null | undefined): Ruleset {
  return value != null && Object.prototype.hasOwnProperty.call(RULESETS, value) ? (value as Ruleset) : DEFAULT_RULESET
}

/** The Ruleset dropdowns' options: Match Settings, the new event form and Settings. */
export const RULESET_CHOICES: readonly { value: Ruleset; name: string }[] = Object.entries(RULESETS).map(
  ([value, d]) => ({ value: value as Ruleset, name: d.name }),
)

/** "7 or 0", "7, 6 or 0": the scores a called Clutch can earn, highest first. */
export function clutchScoresText(ruleset: Ruleset): string {
  const scores = [...RULESETS[ruleset].clutchScores].sort((a, b) => b - a).map(String)
  return scores.length > 1 ? `${scores.slice(0, -1).join(', ')} or ${scores[scores.length - 1]}` : scores.join('')
}

/** The tag shown on the scoring screen and the Event detail: only a Ruleset other than IATF gets one. */
export function rulesetTag(value: string | null | undefined): string {
  const ruleset = rulesetOrDefault(value)
  return ruleset === DEFAULT_RULESET ? '' : RULESETS[ruleset].name
}

/** The most one axe can score under a Ruleset. */
export function maxAxe(ruleset: Ruleset = DEFAULT_RULESET): number {
  return Math.max(...RULESETS[ruleset].scores)
}

/** The most a called Clutch can score under a Ruleset. */
export function maxClutch(ruleset: Ruleset = DEFAULT_RULESET): number {
  return Math.max(...RULESETS[ruleset].clutchScores)
}

/** A Match's scoring options: Tie breaker, Out of reach, Play all rounds (Casual Matches use the defaults). */
export interface MatchOptions {
  /** A Match level on Rounds goes to a Tie Breaker; off, the higher total wins (level totals: a tie) */
  tiebreakers: boolean
  /** A round ends early once the trailing side can't catch up */
  outOfReach: boolean
  /** Every round is played; off, the match ends once someone has won most rounds */
  playAllRounds: boolean
}

export const DEFAULT_MATCH_OPTIONS: MatchOptions = { tiebreakers: true, outOfReach: false, playAllRounds: true }

export function emptyRound(): Slot[] {
  return Array<Slot>(THROWS).fill(null)
}

export function roundTotal(slots: Slot[]): number {
  return slots.reduce((sum, slot) => sum + (slot ? slot.value : 0), 0)
}

export function throwCount(slots: Slot[]): number {
  return slots.filter(slot => slot !== null).length
}

export function isRoundComplete(scores1: Slot[], scores2: Slot[]): boolean {
  return scores1.every(s => s !== null) && scores2.every(s => s !== null)
}

/**
 * The most a side can still add this round: the Ruleset's best axe for each
 * axe left, its best Clutch if its last axe is still to come.
 */
export function maxStillToScore(slots: Slot[], ruleset: Ruleset = DEFAULT_RULESET): number {
  const left = slots.length - throwCount(slots)
  if (left <= 0) return 0
  return (left - 1) * maxAxe(ruleset) + maxClutch(ruleset)
}

/** One side is behind by more than it can still score this round. */
export function isOutOfReach(scores1: Slot[], scores2: Slot[], ruleset: Ruleset = DEFAULT_RULESET): boolean {
  const t1 = roundTotal(scores1), t2 = roundTotal(scores2)
  return t1 + maxStillToScore(scores1, ruleset) < t2 || t2 + maxStillToScore(scores2, ruleset) < t1
}

/** The round is decided: every axe thrown, or (with Out of Reach) one side can't catch up. */
export function isRoundOver(
  scores1: Slot[],
  scores2: Slot[],
  options: MatchOptions = DEFAULT_MATCH_OPTIONS,
  ruleset: Ruleset = DEFAULT_RULESET,
): boolean {
  return isRoundComplete(scores1, scores2) || (options.outOfReach && isOutOfReach(scores1, scores2, ruleset))
}

export type Outcome = 'p1' | 'p2' | 'tie'

export function outcome(p1: number, p2: number): Outcome {
  return p1 > p2 ? 'p1' : p2 > p1 ? 'p2' : 'tie'
}

export interface RoundWins {
  p1: number
  p2: number
}

/** Rounds taken by each player. A level round counts for neither. */
export function countRoundWins(rounds: RoundScores[]): RoundWins {
  let p1 = 0, p2 = 0
  for (const r of rounds) {
    const result = outcome(roundTotal(r.scores1), roundTotal(r.scores2))
    if (result === 'p1') p1++
    else if (result === 'p2') p2++
  }
  return { p1, p2 }
}

/**
 * The live round's scores counted alongside the completed rounds, once the
 * live round is complete.
 */
export function roundsSoFar(
  completed: RoundScores[],
  live: RoundScores,
  options: MatchOptions = DEFAULT_MATCH_OPTIONS,
  ruleset: Ruleset = DEFAULT_RULESET,
): RoundScores[] {
  const rounds = [...completed]
  if (isRoundOver(live.scores1, live.scores2, options, ruleset)) rounds.push({ scores1: live.scores1, scores2: live.scores2 })
  return rounds
}

/** Someone has won more than half the rounds: the rest can't change the result. */
export function isClinched(wins: RoundWins, totalRounds: number): boolean {
  return Math.max(wins.p1, wins.p2) > totalRounds / 2
}

/**
 * The game ends when the live round is over and it was the last round. With
 * Play All Rounds off it also ends once someone has won most of the rounds
 * (a 2-0 lead in a 3-round match).
 */
export function isGameOver(
  liveRoundOver: boolean,
  currentRound: number,
  totalRounds: number,
  wins: RoundWins = { p1: 0, p2: 0 },
  options: MatchOptions = DEFAULT_MATCH_OPTIONS,
): boolean {
  if (!liveRoundOver) return false
  return currentRound === totalRounds || (!options.playAllRounds && isClinched(wins, totalRounds))
}

/**
 * Who won a finished game, without the tie breaker: more rounds, or with tie
 * breakers off and rounds level, the higher total. 'tie' when nothing splits them.
 */
export function gameOutcome(rounds: RoundScores[], options: MatchOptions = DEFAULT_MATCH_OPTIONS): Outcome {
  const wins = countRoundWins(rounds)
  const byRounds = outcome(wins.p1, wins.p2)
  if (byRounds !== 'tie' || options.tiebreakers) return byRounds
  const total = (side: 'scores1' | 'scores2') => rounds.reduce((sum, r) => sum + roundTotal(r[side]), 0)
  return outcome(total('scores1'), total('scores2'))
}

export interface RoundRow {
  round: number
  t1: number | null
  t2: number | null
  status: Outcome | 'in-progress' | 'pending'
}

/** One row per scheduled round for the results table. */
export function roundRows(
  completed: RoundScores[],
  live: RoundScores,
  currentRound: number,
  totalRounds: number,
  options: MatchOptions = DEFAULT_MATCH_OPTIONS,
  ruleset: Ruleset = DEFAULT_RULESET,
): RoundRow[] {
  return Array.from({ length: totalRounds }, (_, i) => {
    const round = i + 1
    const past = completed[i]
    if (round < currentRound && past) {
      const t1 = roundTotal(past.scores1), t2 = roundTotal(past.scores2)
      return { round, t1, t2, status: outcome(t1, t2) }
    } else if (round === currentRound) {
      const t1 = roundTotal(live.scores1), t2 = roundTotal(live.scores2)
      const done = isRoundOver(live.scores1, live.scores2, options, ruleset)
      return { round, t1, t2, status: done ? outcome(t1, t2) : 'in-progress' }
    }
    return { round, t1: null, t2: null, status: 'pending' }
  })
}

/** Sides swap every round; the tie breaker keeps player 1 on the left throughout. */
export function sidesSwapped(round: number, inTiebreak: boolean): boolean {
  return inTiebreak ? false : (round - 1) % 2 === 1
}

/**
 * Put a score into a slot (mutates `slots`): over `selectedIndex` when a
 * placed score is being replaced, otherwise into the first empty slot.
 * Returns where it went and what it replaced, or null when the round is full.
 */
export function placeScore(slots: Slot[], entry: ScoreEntry, selectedIndex: number | null): { index: number; previous: Slot } | null {
  if (selectedIndex !== null) {
    const previous = slots[selectedIndex] ?? null
    slots[selectedIndex] = entry
    return { index: selectedIndex, previous }
  }
  const index = slots.indexOf(null)
  if (index === -1) return null
  slots[index] = entry
  return { index, previous: null }
}

// --- Tie breaker -------------------------------------------------------------
// Equal rounds taken is a draw; sudden death settles it. One throw per side at
// bulls; both sticking a bull goes up to clutch; three clutch attempts in a row
// with neither hitting drops back down to bulls.

export interface Tiebreak {
  phase: 'bull' | 'clutch'
  /** One entry per attempt; the last one is the attempt being thrown. */
  s1: Slot[]
  s2: Slot[]
  missedClutchRounds: number
  winner: PlayerSide | null
}

export function newTiebreak(): Tiebreak {
  return { phase: 'bull', s1: [null], s2: [null], missedClutchRounds: 0, winner: null }
}

export function isTiebreakActive(tb: Tiebreak | null): tb is Tiebreak {
  return !!tb && !tb.winner
}

/** Whether a side has already thrown in the current attempt. */
export function tiebreakThrown(tb: Tiebreak | null, player: PlayerSide): boolean {
  if (!tb) return false
  const arr = player === 1 ? tb.s1 : tb.s2
  return arr[arr.length - 1] !== null
}

/**
 * The current attempt's number (from 1): the server stores each Tie Breaker
 * attempt on the Match, not as a Round (ADR 0001).
 */
export function currentAttemptNumber(tb: Tiebreak): number {
  return tb.s1.length
}

/**
 * Record a tie-break throw into the current attempt (mutates `tb`). Returns
 * false when it was not accepted: the tie breaker is over, or that side has
 * already thrown this attempt.
 */
export function recordTiebreakThrow(tb: Tiebreak, player: PlayerSide, entry: ScoreEntry): boolean {
  if (tb.winner) return false
  const arr = player === 1 ? tb.s1 : tb.s2
  const idx = arr.length - 1
  if (arr[idx] !== null) return false
  arr[idx] = entry
  return true
}

/**
 * Settle the current attempt once both sides have thrown (mutates `tb`).
 * 'pending' — a side has yet to throw; 'decided' — `tb.winner` is set;
 * 'next' — still level, a fresh attempt has been opened.
 */
export function resolveTiebreakAttempt(tb: Tiebreak, ruleset: Ruleset = DEFAULT_RULESET): 'pending' | 'decided' | 'next' {
  const idx = tb.s1.length - 1
  const e1 = tb.s1[idx], e2 = tb.s2[idx]
  if (!e1 || !e2) return 'pending'
  const v1 = e1.value, v2 = e2.value
  if (v1 !== v2) {
    tb.winner = v1 > v2 ? 1 : 2
    return 'decided'
  }
  if (tb.phase === 'bull') {
    // Both stuck their bulls — they may go up for clutch
    if (v1 === RULESETS[ruleset].bull) tb.phase = 'clutch'
  } else if (v1 > 0) {
    // Both landed a called clutch: the misses start over. Level plain throws leave the count alone
    if (e1.clutch && e2.clutch) tb.missedClutchRounds = 0
  } else {
    tb.missedClutchRounds++
    if (tb.missedClutchRounds >= MISSED_CLUTCH_LIMIT) {
      tb.phase = 'bull'
      tb.missedClutchRounds = 0
    }
  }
  // Still tied — open a fresh slot for the next attempt
  tb.s1.push(null)
  tb.s2.push(null)
  return 'next'
}

/** The last attempt (from 0) that has a throw: the only one that can still be corrected. */
function latestThrownAttempt(tb: Tiebreak): number {
  const last = tb.s1.length - 1
  return tb.s1[last] || tb.s2[last] ? last : last - 1
}

/** Whether a side's throw in attempt `index` (from 0) can still be replaced. */
export function isTiebreakThrowEditable(tb: Tiebreak, player: PlayerSide, index: number): boolean {
  return index === latestThrownAttempt(tb) && !!(player === 1 ? tb.s1 : tb.s2)[index]
}

/** The tie breaker as it stood after its first `count` attempts, thrown again in order. */
function replayTiebreak(tb: Tiebreak, count: number, ruleset: Ruleset): Tiebreak {
  const replayed = newTiebreak()
  for (let i = 0; i < count; i++) {
    replayed.s1[i] = tb.s1[i] ?? null
    replayed.s2[i] = tb.s2[i] ?? null
    resolveTiebreakAttempt(replayed, ruleset)
  }
  return replayed
}

/**
 * Replace a side's throw in the latest attempt that has one (in place):
 * the phase, missed-clutch count, winner and open attempt are worked out
 * again. Returns the throw it replaced, or null when that side has none there.
 */
export function replaceTiebreakThrow(
  tb: Tiebreak, player: PlayerSide, entry: ScoreEntry, ruleset: Ruleset = DEFAULT_RULESET,
): Slot {
  const index = latestThrownAttempt(tb)
  const arr = player === 1 ? tb.s1 : tb.s2
  const previous = arr[index] ?? null
  if (!previous) return null
  arr[index] = entry
  Object.assign(tb, replayTiebreak(tb, index + 1, ruleset))
  return previous
}

// --- The Ghost -------------------------------------------------------------------
// In a Ghost Match the Ghost scores 0 on every throw, Tie Breaker throws
// included. It never throws by hand: it answers each Player throw.

/** Where the Player just threw: a slot of the round on display, or the Tie Breaker. */
export type GhostTurn = { round: RoundScores; index: number } | { tiebreak: Tiebreak }

/**
 * The Ghost answers a Player throw (mutates the round or Tie Breaker): its 0
 * goes into the matching Round slot, or into the current Tie Breaker attempt.
 * Returns the Ghost's throw, or null when it has already thrown there.
 */
export function ghostAnswers(ghostSide: PlayerSide, turn: GhostTurn): ScoreEntry | null {
  const entry: ScoreEntry = { value: 0 }
  if ('tiebreak' in turn) return recordTiebreakThrow(turn.tiebreak, ghostSide, entry) ? entry : null
  const slots = ghostSide === 1 ? turn.round.scores1 : turn.round.scores2
  if (slots[turn.index] !== null) return null
  slots[turn.index] = entry
  return entry
}

// --- Scoring pads --------------------------------------------------------------

export interface PadState {
  /** The Ghost's side in a Ghost Match, or null. */
  ghostSide: PlayerSide | null
  /** A placed score selected for replacement. */
  selected: { player: PlayerSide; index: number } | null
  /** An earlier round is open for review/editing. */
  reviewing: boolean
  /** The round on display is over: its throws can be edited, but it takes no new one. */
  roundOver: boolean
  tiebreak: Tiebreak | null
  /** Throws so far in the live round. */
  throws1: number
  throws2: number
}

/**
 * Alternating-throw rules only gate the live round; past rounds edit freely.
 * A round that is over takes no new throw, only edits of the placed ones.
 * During a tie breaker a side locks once its throw for the current attempt is in.
 */
export function isPadDisabled(player: PlayerSide, s: PadState): boolean {
  if (player === s.ghostSide) return true // the ghost never throws by hand
  if (s.selected?.player === player) return false // editing a placed score
  if (!s.reviewing && isTiebreakActive(s.tiebreak)) return tiebreakThrown(s.tiebreak, player)
  if (s.roundOver) return true
  if (s.reviewing) return false
  return player === 1 ? s.throws1 > s.throws2 : s.throws2 > s.throws1
}

/**
 * Clutch can be called on a side's final throw of a round, or in the tie
 * breaker's clutch phase (correcting a tie-break throw: the phase its attempt
 * was thrown in). Reviewing a past round, only when re-entering that
 * side's final throw: the API refuses a Clutch anywhere else.
 */
export function isClutchAvailable(player: PlayerSide, s: PadState, ruleset: Ruleset = DEFAULT_RULESET): boolean {
  // Replacing the last and final throw? Clutch is still on the table.
  const replacingLast = s.selected?.player === player && s.selected.index === THROWS - 1
  if (s.reviewing) return replacingLast
  if (s.tiebreak && s.selected?.player === player) {
    return replayTiebreak(s.tiebreak, s.selected.index, ruleset).phase === 'clutch'
  }
  if (isTiebreakActive(s.tiebreak)) return s.tiebreak.phase === 'clutch'
  if (replacingLast) return true
  return (player === 1 ? s.throws1 : s.throws2) === THROWS - 1
}

// --- Restoring from the server -------------------------------------------------

/**
 * Rebuild the Tie Breaker from the Match's saved attempts by replaying them,
 * so its phase, missed-clutch count and winner come out as they were thrown.
 * A level, fully thrown last attempt leaves the next one open; a half-thrown
 * one stays current. Null when the Match has no Tie Breaker.
 */
export function restoreTiebreak(
  attempts: ApiTieBreakerAttempt[],
  player1Id: string,
  player2Id: string,
  ruleset: Ruleset = DEFAULT_RULESET,
): Tiebreak | null {
  if (!attempts.length) return null
  const tb = newTiebreak()
  for (const attempt of attempts) {
    for (const t of attempt.throws) {
      const side: PlayerSide | null = t.player_id === player1Id ? 1 : t.player_id === player2Id ? 2 : null
      if (side === null) continue
      recordTiebreakThrow(tb, side, { value: t.points, clutch: !!t.clutch_called, drop: !!t.is_drop, throwId: t.throw_id })
    }
    resolveTiebreakAttempt(tb, ruleset)
  }
  return tb
}

export interface RestoredMatch {
  completed: RoundScores[]
  currentRound: number
  scores1: Slot[]
  scores2: Slot[]
}

/**
 * Rebuild a match's regular rounds from its saved rounds and throws. Throws
 * fill each player's slots in timestamp order. Leading complete rounds become
 * completed rounds; the first incomplete (or missing) round — or the last
 * scheduled round, even when complete — becomes the live round. The Tie
 * Breaker is not a Round: see `restoreTiebreak`.
 */
export function restoreMatch(
  roundIdBySeq: Record<number, string>,
  throws: ApiThrow[],
  player1Id: string,
  player2Id: string,
  totalRounds: number,
  options: MatchOptions = DEFAULT_MATCH_OPTIONS,
  ruleset: Ruleset = DEFAULT_RULESET,
): RestoredMatch {
  const bySeq: Record<number, { arr1: Slot[]; arr2: Slot[] }> = {}
  for (const [seq, roundId] of Object.entries(roundIdBySeq)) {
    const arr1 = emptyRound()
    const arr2 = emptyRound()
    const roundThrows = throws
      .filter(t => t.round_id === roundId)
      .sort((a, b) => (a.timestamp < b.timestamp ? -1 : 1))
    for (const t of roundThrows) {
      const arr = t.player_id === player1Id ? arr1 : t.player_id === player2Id ? arr2 : null
      if (!arr) continue
      const idx = arr.indexOf(null)
      if (idx !== -1) arr[idx] = { value: t.points, clutch: !!t.clutch_called, drop: !!t.is_drop, throwId: t.throw_id }
    }
    bySeq[Number(seq)] = { arr1, arr2 }
  }

  const completed: RoundScores[] = []
  let currentRound = 1
  let live: { arr1: Slot[]; arr2: Slot[] } | null = null
  for (let seq = 1; seq <= totalRounds; seq++) {
    const entry = bySeq[seq]
    const over = !!entry && isRoundOver(entry.arr1, entry.arr2, options, ruleset)
    // A round after which the match was already decided (Play All Rounds off)
    // stays the live, last round
    const decided = !!entry && over && !options.playAllRounds
      && isClinched(countRoundWins([...completed, { scores1: entry.arr1, scores2: entry.arr2 }]), totalRounds)
    if (entry && over && seq < totalRounds && !decided) {
      completed.push({ scores1: entry.arr1, scores2: entry.arr2 })
      continue
    }
    currentRound = seq
    live = entry ?? null
    break
  }
  return {
    completed,
    currentRound,
    scores1: live ? live.arr1 : emptyRound(),
    scores2: live ? live.arr2 : emptyRound(),
  }
}
