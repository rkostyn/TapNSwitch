// Server sync for the Match on the scoring screen. Each placed score gets a
// client-minted throw_id and goes to the persisted outbox (throwOutbox), which
// creates its Round if needed, or names its Tie Breaker attempt, and delivers
// it, retrying until the server has it; an edit is one replace of that Throw.
// An event match is rebuilt from the server (its Rounds, Throws and Tie
// Breaker), plus any saves still waiting in the outbox, when it is opened.
// Casual matches (no MatchContext) never touch the server.

import { computed, ref, watch } from 'vue'
import {
  apiErrorMessage,
  errorStatus,
  finishMatch,
  getMatch,
  getRoundsByMatch,
  getThrows,
  reopenMatch,
  type ApiThrow,
  type ApiTieBreakerAttempt,
} from '../api'
import { releaseMatch } from '../matchLock'
import type { MatchContext } from '../match'
import type { PlayerSide, ScoreEntry, Slot } from '../scoring/types'
import { throwOutbox } from '../throwOutbox'

export function useMatchSync(context: () => MatchContext | null) {
  // Generated once per casual match; the event match id when one is selected
  const matchId = ref<string>(crypto.randomUUID())
  const roundIdBySeq = ref<Record<number, string>>({}) // round sequence -> round_id on the server
  const localError = ref('')
  // The Match could not be loaded: its board must not be scored
  const loadFailed = ref(false)
  // The Match was deleted, on its own or with its Event: nothing left to retry
  const gone = ref(false)
  const finishing = ref(false)
  const reopening = ref(false)
  // The Match is finished on the server: its scores can be edited, but it takes no new Round
  const finished = ref(false)

  // Deliver saves left waiting from before a reload
  throwOutbox.resume()

  /** Saves of this Match not yet on the server. */
  const unsavedCount = computed(() => (context() ? throwOutbox.pending(matchId.value).length : 0))
  const syncError = computed(() => localError.value || (context() ? throwOutbox.problem(matchId.value) : ''))
  /** Saves of this Match the server refused: goes up with each, so the board can reload what the server has. */
  const refusals = computed(() => (context() ? throwOutbox.refusals(matchId.value) : 0))

  /** A score whose save has not reached the server yet. */
  function isUnsaved(slot: Slot | undefined): boolean {
    return !!context() && throwOutbox.isUnsaved(slot?.throwId)
  }

  function clear() {
    roundIdBySeq.value = {}
    localError.value = ''
    loadFailed.value = false
    finished.value = context()?.isFinished ?? false
    gone.value = false
  }

  function markGone() {
    gone.value = true
    loadFailed.value = true
    localError.value = 'This Match was deleted, or its Event was. Its scores can no longer be saved.'
  }

  function ensureRound(seq: number): Promise<void> {
    const ctx = context()
    if (!ctx || roundIdBySeq.value[seq]) return Promise.resolve()
    // Finished matches can't grow new rounds — only existing ones are editable
    if (finished.value) return Promise.resolve()
    const id = matchId.value
    return throwOutbox.roundFor(id, seq, ctx.player1Id, ctx.player2Id).then(roundId => {
      if (matchId.value === id) roundIdBySeq.value = { ...roundIdBySeq.value, [seq]: roundId }
    })
  }

  /** Create a round without waiting; a failure shows `message` in the sync banner. */
  function startRoundInBackground(seq: number, message: string) {
    ensureRound(seq).catch(e => {
      console.error(`Failed to start round ${seq} of match ${matchId.value}`, e)
      if (errorStatus(e) === 404) return markGone()
      localError.value = message
    })
  }

  /**
   * Save a placed score, or a new score for `oldEntry`'s slot. A new score gets
   * a fresh `entry.throwId`; an edited one keeps the old Throw's id, and the
   * server replaces its score in one write.
   */
  function saveThrow(entry: ScoreEntry, player: PlayerSide, oldEntry: Slot | undefined, roundSeq: number) {
    const ctx = context()
    if (!ctx) return
    const score = { points: entry.value, clutch: !!entry.clutch, drop: !!entry.drop }
    if (oldEntry?.throwId) {
      entry.throwId = oldEntry.throwId
      throwOutbox.enqueue({ kind: 'edit', matchId: matchId.value, throwId: entry.throwId, ...score })
      return
    }
    throwOutbox.enqueue({
      kind: 'submit', roundSeq, player1Id: ctx.player1Id, player2Id: ctx.player2Id, ...newThrow(ctx, entry, player),
    })
  }

  /** A new Throw for `entry` (given a fresh throw_id) by `player`, as the outbox sends it. */
  function newThrow(ctx: MatchContext, entry: ScoreEntry, player: PlayerSide) {
    entry.throwId = crypto.randomUUID()
    return {
      matchId: matchId.value, throwId: entry.throwId, playerId: player === 1 ? ctx.player1Id : ctx.player2Id,
      eventId: ctx.eventId ?? null, points: entry.value, clutch: !!entry.clutch, drop: !!entry.drop,
    }
  }

  /**
   * Save a Tie Breaker throw into `attempt` (from 1) on the Match. The outbox
   * sends a Match's saves in order, so the throw that opens an attempt is
   * stored before the one that follows it.
   */
  function saveTiebreakThrow(entry: ScoreEntry, player: PlayerSide, attempt: number) {
    const ctx = context()
    if (!ctx) return
    throwOutbox.enqueue({ kind: 'tieBreakerSubmit', tieBreakerAttempt: attempt, ...newThrow(ctx, entry, player) })
  }

  /** Save the new score of a Tie Breaker throw, which keeps the old one's id. */
  function saveTieBreakerEdit(entry: ScoreEntry, oldEntry: ScoreEntry) {
    if (!context() || !oldEntry.throwId) return
    entry.throwId = oldEntry.throwId
    throwOutbox.enqueue({
      kind: 'tieBreakerEdit', matchId: matchId.value, throwId: entry.throwId,
      points: entry.value, clutch: !!entry.clutch, drop: !!entry.drop,
    })
  }

  /** Delete a cleared score's throw. */
  function removeThrow(old: Slot | undefined) {
    if (!context() || !old?.throwId) return
    throwOutbox.enqueue({ kind: 'delete', matchId: matchId.value, throwId: old.throwId })
  }

  /**
   * Load an event match's rounds, throws and Tie Breaker. `restore` rebuilds
   * local state from them (with the outbox's waiting saves applied) and
   * returns the live round number, which is then made to exist on the server.
   * If the load fails, `loadFailed` is set and nothing is restored.
   */
  async function load(
    ctx: MatchContext,
    restore: (throws: ApiThrow[], roundIdBySeq: Record<number, string>, tieBreaker: ApiTieBreakerAttempt[]) => number,
  ) {
    let liveRound: number
    // Opened here, so this Client holds the Lock: saves held since another took the Match are dropped
    throwOutbox.forfeit(ctx.matchId)
    try {
      const [rounds, throws, match] = await Promise.all([
        getRoundsByMatch(ctx.matchId),
        getThrows({ matchId: ctx.matchId }),
        getMatch(ctx.matchId),
      ])
      const map: Record<number, string> = {}
      for (const r of rounds) map[r.sequence] = r.round_id
      roundIdBySeq.value = map
      finished.value = match.is_finished
      throwOutbox.rememberRounds(ctx.matchId, map)
      const shown = throwOutbox.overlay(ctx.matchId, throws, map)
      const tieBreaker = throwOutbox.overlayTieBreaker(ctx.matchId, match.tie_breaker ?? [])
      liveRound = restore(shown.throws, shown.roundIdBySeq, tieBreaker)
    } catch (e) {
      console.error(`Failed to load match ${ctx.matchId} from the server`, e)
      if (errorStatus(e) === 404) return markGone()
      loadFailed.value = true
      localError.value = 'Could not load this Match from the server.'
      return
    }
    await ensureRound(liveRound).catch(e => {
      console.error(`Failed to start round ${liveRound} of match ${ctx.matchId}`, e)
    })
  }

  /** Finish the event match and release its lock. Resolves true on success. */
  async function finish(): Promise<boolean> {
    if (unsavedCount.value) {
      localError.value = 'Some scores are not saved yet. Finish once they are saved.'
      return false
    }
    finishing.value = true
    localError.value = ''
    try {
      await finishMatch(matchId.value)
      await releaseMatch(matchId.value)
      return true
    } catch (e) {
      console.error(`Failed to finish match ${matchId.value}`, e)
      if (errorStatus(e) === 404) markGone()
      else localError.value = apiErrorMessage(e, 'Failed to finish the match.')
      return false
    } finally {
      finishing.value = false
    }
  }

  // An edit can leave a finished Match needing a Tie Breaker, and the server
  // then Reopens it (settle_edited_match). A later edit may give it a winner
  // again without finishing it, so ask the server rather than work it out here.
  watch(unsavedCount, async (now, before) => {
    if (now > 0 || !before || !finished.value) return
    const id = matchId.value
    try {
      const match = await getMatch(id)
      if (matchId.value === id && !match.is_finished) finished.value = false
    } catch (e) {
      console.error(`Failed to check whether match ${id} is still finished`, e)
      if (matchId.value !== id) return
      if (errorStatus(e) === 404) markGone()
      else localError.value = 'Could not check this Match on the server. Open it again to see whether it is finished.'
    }
  })

  /** Put the finished Match back into play, its scores kept. A refusal shows the server's reason. */
  async function reopen() {
    reopening.value = true
    localError.value = ''
    try {
      await reopenMatch(matchId.value)
      finished.value = false
    } catch (e) {
      console.error(`Failed to reopen match ${matchId.value}`, e)
      if (errorStatus(e) === 404) markGone()
      else localError.value = apiErrorMessage(e, 'Failed to reopen the match.')
    } finally {
      reopening.value = false
    }
  }

  /**
   * Leave a finished match after editing its scores — the API recomputes the
   * winner on every edit, so there is nothing to re-finish.
   */
  async function leave() {
    await releaseMatch(matchId.value)
  }

  return {
    matchId,
    roundIdBySeq,
    syncError,
    refusals,
    loadFailed,
    gone,
    unsavedCount,
    finishing,
    reopening,
    finished,
    isUnsaved,
    clear,
    ensureRound,
    startRoundInBackground,
    saveThrow,
    saveTiebreakThrow,
    saveTieBreakerEdit,
    removeThrow,
    load,
    finish,
    reopen,
    leave,
  }
}

export type MatchSync = ReturnType<typeof useMatchSync>
