// Local game state for the match on the scoreboard: the live round, completed
// rounds, a round under review, a selected score being replaced, and the tie
// breaker. Rules come from scoring/rules; every change is handed to the
// server sync, which ignores it for casual matches.

import { computed, ref, watch } from 'vue'
import { GHOST_PLAYER_ID } from '../config'
import type { MatchContext } from '../match'
import {
  THROWS,
  countRoundWins,
  emptyRound,
  isClutchAvailable,
  DEFAULT_MATCH_OPTIONS,
  gameOutcome,
  ghostAnswers,
  isGameOver,
  isPadDisabled,
  isRoundOver,
  isTiebreakActive,
  isTiebreakThrowEditable,
  newTiebreak,
  placeScore,
  recordTiebreakThrow,
  replaceTiebreakThrow,
  resolveTiebreakAttempt,
  restoreMatch,
  restoreTiebreak,
  roundRows,
  roundsSoFar,
  sidesSwapped as sidesSwappedFor,
  throwCount,
  currentAttemptNumber,
  type GhostTurn,
  type PadState,
  type PlayerSide,
  type RoundScores,
  type ScoreEntry,
  type ScorePayload,
  type Slot,
  type Ruleset,
  type Tiebreak,
} from '../scoring/rules'
import type { MatchSync } from './useMatchSync'

export interface ScoringProps {
  player1Name: string
  player2Name: string
  totalRounds: number
  matchContext: MatchContext | null
  /** The Match's Ruleset: the scores its Throws can earn */
  ruleset: Ruleset
}

/** Two taps this close together are one double tap, on the pads. */
export const DOUBLE_TAP_MS = 350

export function useMatchScoring(props: ScoringProps, sync: MatchSync) {
  const currentRound = ref(1)
  const scores1 = ref<Slot[]>(emptyRound())
  const scores2 = ref<Slot[]>(emptyRound())
  const completedRounds = ref<RoundScores[]>([])
  const selected = ref<{ player: PlayerSide; index: number } | null>(null)
  // A previously played round selected for review/editing; null = live round
  const viewedRound = ref<number | null>(null)
  const tiebreak = ref<Tiebreak | null>(null)

  const displayRound = computed(() => viewedRound.value ?? currentRound.value)

  // --- Tie breaker state ---------------------------------------------------
  // The tie breaker as long as the match is level. A round edit that splits the
  // match sets it aside, its attempts kept, until another edit levels it again.
  const tiebreakInPlay = computed(() => (levelOnRounds.value ? tiebreak.value : null))
  const tiebreakActive = computed(() => isTiebreakActive(tiebreakInPlay.value))
  // The tie breaker plays out in the main score grid rather than a separate box,
  // unless the user has stepped away to review an earlier round.
  const showTiebreak = computed(() => !!tiebreakInPlay.value && !viewedRound.value)
  const tiebreakInProgress = computed(() => showTiebreak.value && !tiebreak.value?.winner)

  // --- What the grid shows -------------------------------------------------
  // The tie breaker keeps the familiar five-slot look; extra attempts pad past it
  const padTiebreak = (arr: Slot[]): Slot[] =>
    arr.length >= THROWS ? arr : [...arr, ...Array<Slot>(THROWS - arr.length).fill(null)]

  // The round under review; viewRound only ever selects a completed round
  const viewedScores = computed(() =>
    viewedRound.value ? completedRounds.value[viewedRound.value - 1] ?? null : null
  )

  const displayScores1 = computed(() =>
    showTiebreak.value && tiebreak.value ? padTiebreak(tiebreak.value.s1)
    : viewedScores.value ? viewedScores.value.scores1
    : scores1.value
  )
  const displayScores2 = computed(() =>
    showTiebreak.value && tiebreak.value ? padTiebreak(tiebreak.value.s2)
    : viewedScores.value ? viewedScores.value.scores2
    : scores2.value
  )

  const sidesSwapped = computed(() => sidesSwappedFor(displayRound.value, showTiebreak.value))

  // Rows in the score grid: five per normal round. The tie breaker shows five
  // slots too, growing (and scrolling) only once sudden death runs past them.
  const slotCount = computed(() =>
    showTiebreak.value && tiebreak.value ? Math.max(THROWS, tiebreak.value.s1.length) : THROWS
  )

  // Ghost Match: one side is the Ghost, which scores 0 on every throw, Tie
  // Breaker throws included. It answers every Player throw, never by hand.
  const ghostSide = computed<PlayerSide | null>(() =>
    props.matchContext?.player1Id === GHOST_PLAYER_ID ? 1
    : props.matchContext?.player2Id === GHOST_PLAYER_ID ? 2
    : null
  )

  // --- Live round and match result ----------------------------------------
  // The Event's scoring options; Casual Matches use the defaults
  const options = computed(() => props.matchContext?.options ?? DEFAULT_MATCH_OPTIONS)

  // Over when every axe is thrown, or (Out of Reach) one side can't catch up
  const roundComplete = computed(() => isRoundOver(scores1.value, scores2.value, options.value, props.ruleset))
  // The round on display (live, or under review) is over
  const displayRoundOver = computed(() =>
    viewedScores.value
      ? isRoundOver(viewedScores.value.scores1, viewedScores.value.scores2, options.value, props.ruleset)
      : roundComplete.value
  )
  const throws1 = computed(() => throwCount(scores1.value))
  const throws2 = computed(() => throwCount(scores2.value))
  const player1Disabled = computed(() => throws1.value > throws2.value)
  const player2Disabled = computed(() => throws2.value > throws1.value)

  // Rounds won so far (the live round counts once it is complete)
  const roundWins = computed(() =>
    countRoundWins(roundsSoFar(completedRounds.value, { scores1: scores1.value, scores2: scores2.value }, options.value, props.ruleset))
  )
  // Every configured round is played, even after one player has a majority
  const gameOver = computed(() =>
    isGameOver(roundComplete.value, currentRound.value, props.totalRounds, roundWins.value, options.value)
  )

  const allRoundRows = computed(() =>
    roundRows(completedRounds.value, { scores1: scores1.value, scores2: scores2.value }, currentRound.value, props.totalRounds, options.value, props.ruleset)
  )

  const playerName = (player: PlayerSide) => (player === 1 ? props.player1Name : props.player2Name)

  /** Once the game is over: the name of whoever took more rounds, or 'tie'. */
  // More rounds; with tie breakers off and rounds level, the higher total
  const overallWinner = computed(() => {
    if (!gameOver.value) return null
    const rounds = roundsSoFar(completedRounds.value, { scores1: scores1.value, scores2: scores2.value }, options.value, props.ruleset)
    const result = gameOutcome(rounds, options.value)
    return result === 'p1' ? props.player1Name : result === 'p2' ? props.player2Name : 'tie'
  })

  // Big axe settles a tie, unless the event turned tie breakers off: then a
  // tie (rounds and totals level) stands, except in the bracket, which needs a winner
  const usesTiebreak = computed(() => options.value.tiebreakers || !!props.matchContext?.bracket)

  // Level, with every round over (a throw may have been deleted from a past
  // one): the match goes to the tie breaker. The API's why_no_tie_breaker.
  const levelOnRounds = computed(() =>
    usesTiebreak.value && gameOver.value && overallWinner.value === 'tie'
    && completedRounds.value.every(r => isRoundOver(r.scores1, r.scores2, options.value, props.ruleset))
  )

  const needsTiebreak = computed(() => levelOnRounds.value && !sync.finished.value)

  // The game's winner once it's over — the tie breaker's winner when the rounds
  // ended level, otherwise whoever took more rounds. Null until the game ends.
  const gameWinner = computed(() =>
    tiebreakInPlay.value?.winner ? playerName(tiebreakInPlay.value.winner)
    : overallWinner.value !== 'tie' ? overallWinner.value
    : null
  )

  // A tied game cannot be finished until the tie breaker settles it
  const tieUnresolved = computed(() => levelOnRounds.value && !tiebreakInPlay.value?.winner)

  // --- Pads -----------------------------------------------------------------
  const padState = computed<PadState>(() => ({
    ghostSide: ghostSide.value,
    selected: selected.value,
    reviewing: !!viewedRound.value,
    roundOver: displayRoundOver.value,
    tiebreak: tiebreakInPlay.value,
    throws1: throws1.value,
    throws2: throws2.value,
  }))
  // A Match that failed to load can't be scored: its board isn't what the server has
  const padDisabled = (player: PlayerSide) => sync.loadFailed.value || isPadDisabled(player, padState.value)
  const clutchAvailable = (player: PlayerSide) => isClutchAvailable(player, padState.value, props.ruleset)

  /** How many throws each player has in the round or tie breaker on display. */
  const shownThrows = computed(() => ({ p1: throwCount(displayScores1.value), p2: throwCount(displayScores2.value) }))

  /**
   * Whose throw comes next in the round or tie breaker on display: whoever has
   * thrown less, else the player on the left. In a ghost match, always the
   * player. Null when it is over.
   */
  const nextThrower = computed<PlayerSide | null>(() => {
    if (ghostSide.value) return ghostSide.value === 1 ? 2 : 1
    if (showTiebreak.value ? !tiebreakActive.value : displayRoundOver.value) return null
    const { p1, p2 } = shownThrows.value
    if (p1 !== p2) return p1 < p2 ? 1 : 2
    return sidesSwapped.value ? 2 : 1
  })

  // --- Actions --------------------------------------------------------------
  // A Tie Breaker restored from the server carries on where it was: its next
  // throw goes into its current attempt, never an old one
  function startTiebreak() {
    if (!tiebreak.value) tiebreak.value = newTiebreak()
  }

  function tiebreakScore(player: PlayerSide, payload: ScorePayload) {
    const tb = tiebreak.value
    if (!tb) return
    const entry: ScoreEntry = { value: payload.points, clutch: !!payload.clutch, drop: !!payload.drop }
    if (!recordTiebreakThrow(tb, player, entry)) return
    const attempt = currentAttemptNumber(tb)
    sync.saveTiebreakThrow(entry, player, attempt)
    saveGhostAnswer(player, { tiebreak: tb }, (ghostEntry, ghost) => sync.saveTiebreakThrow(ghostEntry, ghost, attempt))
    resolveTiebreakAttempt(tb, props.ruleset)
    selected.value = null // it may have been in an attempt that is now an earlier one
  }

  /** Replace the selected throw of the latest tie breaker attempt. */
  function correctTiebreakThrow(player: PlayerSide, payload: ScorePayload) {
    const tb = tiebreak.value
    if (!tb) return
    const entry: ScoreEntry = { value: payload.points, clutch: !!payload.clutch, drop: !!payload.drop }
    const previous = replaceTiebreakThrow(tb, player, entry, props.ruleset)
    if (previous) sync.editTiebreakThrow(entry, previous)
    selected.value = null
  }

  function applyScore(player: PlayerSide, payload: ScorePayload) {
    if (!payload || typeof payload.points !== 'number') return
    const entry: ScoreEntry = { value: payload.points, clutch: !!payload.clutch, drop: !!payload.drop }
    const arr = player === 1 ? displayScores1.value : displayScores2.value
    const replacing = selected.value?.player === player ? selected.value.index : null
    const placed = placeScore(arr, entry, replacing)
    if (!placed) return
    if (replacing !== null) selected.value = null
    const round = displayRound.value
    sync.saveThrow(entry, player, placed.previous, round)
    const scores = { scores1: displayScores1.value, scores2: displayScores2.value }
    saveGhostAnswer(player, { round: scores, index: placed.index }, (ghostEntry, ghost) => sync.saveThrow(ghostEntry, ghost, null, round))
  }

  // In a Ghost Match the Ghost answers each Player throw with a 0, saved to
  // the server like any other throw, so the round or attempt can settle.
  function saveGhostAnswer(player: PlayerSide, turn: GhostTurn, save: (entry: ScoreEntry, ghost: PlayerSide) => void) {
    const g = ghostSide.value
    if (g === null || player === g) return
    const entry = ghostAnswers(g, turn)
    if (entry) save(entry, g)
  }

  // When a placed score was last replaced: the second tap of a double tap then
  // finds nothing selected, and must not enter a new throw
  let replacedAt = 0

  // The score panels do double duty: during a tie breaker they record the
  // sudden-death throws; otherwise they score the round on display.
  function score(player: PlayerSide, payload: ScorePayload) {
    if (padDisabled(player)) return
    const replacing = selected.value?.player === player
    if (!replacing && Date.now() - replacedAt < DOUBLE_TAP_MS) return
    replacedAt = replacing ? Date.now() : 0
    if (!showTiebreak.value) applyScore(player, payload)
    else if (replacing) correctTiebreakThrow(player, payload)
    else if (tiebreakActive.value) tiebreakScore(player, payload)
  }

  function clearScore(player: PlayerSide, index: number) {
    const arr = player === 1 ? displayScores1.value : displayScores2.value
    const old = arr[index]
    arr[index] = null
    sync.removeThrow(old)
  }

  function nextRound() {
    completedRounds.value.push({ scores1: [...scores1.value], scores2: [...scores2.value] })
    currentRound.value++
    scores1.value = emptyRound()
    scores2.value = emptyRound()
    selected.value = null
    viewedRound.value = null
    sync.startRoundInBackground(currentRound.value, 'Could not start the round on the server.')
  }

  // Click a round in the results table to review/edit it, even after the match ended
  function viewRound(roundNum: number) {
    if (roundNum > currentRound.value) return
    selected.value = null
    viewedRound.value = roundNum === currentRound.value ? null : roundNum
  }

  // A tie-break throw can be corrected in the latest attempt, until the match
  // is finished; the ghost's never
  function canCorrectTiebreak(player: PlayerSide, index: number) {
    return !sync.finished.value && player !== ghostSide.value
      && !!tiebreak.value && isTiebreakThrowEditable(tiebreak.value, player, index)
  }

  /** Select a placed score to replace or delete, or deselect it. */
  function selectScore(player: PlayerSide, index: number) {
    replacedAt = 0
    if (isSelected(player, index)) {
      selected.value = null
      return
    }
    if (showTiebreak.value && !canCorrectTiebreak(player, index)) return
    selected.value = { player, index }
  }

  function confirmReset() {
    if (!selected.value) return
    clearScore(selected.value.player, selected.value.index)
    selected.value = null
  }

  function isSelected(player: PlayerSide, index: number) {
    return selected.value?.player === player && selected.value?.index === index
  }

  function clear() {
    currentRound.value = 1
    scores1.value = emptyRound()
    scores2.value = emptyRound()
    completedRounds.value = []
    selected.value = null
    viewedRound.value = null
    sync.clear()
    tiebreak.value = null
  }

  /** Start over: a fresh casual match, or the selected event match rebuilt from the server. */
  async function reset() {
    clear()
    const ctx = props.matchContext
    if (!ctx) {
      sync.matchId.value = crypto.randomUUID()
      return
    }
    sync.matchId.value = ctx.matchId
    await sync.load(ctx, (throws, roundIdBySeq, tieBreaker) => {
      const restored = restoreMatch(roundIdBySeq, throws, ctx.player1Id, ctx.player2Id, props.totalRounds, ctx.options, props.ruleset)
      completedRounds.value = restored.completed
      currentRound.value = restored.currentRound
      scores1.value = restored.scores1
      scores2.value = restored.scores2
      tiebreak.value = restoreTiebreak(tieBreaker, ctx.player1Id, ctx.player2Id, props.ruleset)
      return currentRound.value
    })
  }

  // The server refused a save (say, an edit that would change the winner of a
  // Bracket Match whose winner has moved on): show its scores, not the refused
  // edit, staying on the Round being edited. The refusal stays in the banner.
  watch(sync.refusals, async (now, before) => {
    if (now <= before) return
    const viewing = viewedRound.value
    await reset()
    if (viewing && viewing < currentRound.value) viewedRound.value = viewing
  })

  // Once an edit that leaves a finished match needing a tie breaker is saved,
  // the server has reopened the match (settle_edited_match)
  watch(sync.unsavedCount, (now, before) => {
    if (now === 0 && before > 0 && sync.finished.value && tieUnresolved.value) sync.finished.value = false
  })

  return {
    // state
    currentRound,
    scores1,
    scores2,
    completedRounds,
    viewedRound,
    tiebreak,
    displayRound,
    displayScores1,
    displayScores2,
    sidesSwapped,
    slotCount,
    showTiebreak,
    tiebreakInProgress,
    roundComplete,
    player1Disabled,
    player2Disabled,
    gameOver,
    allRoundRows,
    needsTiebreak,
    gameWinner,
    tieUnresolved,
    padDisabled,
    clutchAvailable,
    ghostSide,
    selected,
    shownThrows,
    nextThrower,
    // actions
    score,
    startTiebreak,
    nextRound,
    viewRound,
    selectScore,
    confirmReset,
    isSelected,
    reset,
  }
}
