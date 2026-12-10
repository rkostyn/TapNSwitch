// Server sync for the match on the scoreboard: rounds are created on demand,
// each placed score is saved as a throw (an edit deletes the old throw first),
// Tie Breaker throws are saved into their attempt on the Match, and an event
// match is rebuilt from the server when it is opened. Casual matches (no
// MatchContext) never touch the server.

import { ref } from 'vue'
import {
  apiErrorMessage,
  deleteThrow,
  finishMatch,
  getMatch,
  getRoundsByMatch,
  getThrows,
  startRound,
  submitThrow,
  type ApiThrow,
  type ApiTieBreakerAttempt,
} from '../api'
import { releaseMatch } from '../matchLock'
import type { MatchContext } from '../match'
import type { PlayerSide, ScoreEntry, Slot } from '../scoring/types'

export function useMatchSync(context: () => MatchContext | null) {
  // Generated once per casual match; the event match id when one is selected
  const matchId = ref<string>(crypto.randomUUID())
  const roundIdBySeq = ref<Record<number, string>>({}) // round sequence -> round_id on the server
  const syncError = ref('')
  const finishing = ref(false)

  // Rounds being created, so concurrent saves into one round (a Player throw
  // and the Ghost's answer) share a single creation
  let creating = new Map<number, Promise<void>>()
  // Tie Breaker throws are saved one at a time, in the order they were thrown:
  // the first throw of an attempt opens it on the server
  let tiebreakSaves: Promise<void> = Promise.resolve()

  function clear() {
    roundIdBySeq.value = {}
    syncError.value = ''
    creating = new Map()
    tiebreakSaves = Promise.resolve()
  }

  function ensureRound(seq: number): Promise<void> {
    const ctx = context()
    if (!ctx || roundIdBySeq.value[seq]) return Promise.resolve()
    // Finished matches can't grow new rounds — only existing ones are editable
    if (ctx.isFinished) return Promise.resolve()
    const pending = creating.get(seq)
    if (pending) return pending
    const inFlight = creating
    const created = startRound(matchId.value, ctx.player1Id, ctx.player2Id, seq)
      .then(round => {
        roundIdBySeq.value = { ...roundIdBySeq.value, [seq]: round.round_id }
      })
      .finally(() => inFlight.delete(seq))
    inFlight.set(seq, created)
    return created
  }

  /** Create a round without waiting; a failure shows `message` in the sync banner. */
  function startRoundInBackground(seq: number, message: string) {
    ensureRound(seq).catch(e => {
      console.error(`Failed to start round ${seq} of match ${matchId.value}`, e)
      syncError.value = message
    })
  }

  /** Persist a placed/edited score; `entry.throwId` is set once saved. */
  async function saveThrow(entry: ScoreEntry, player: PlayerSide, oldEntry: Slot | undefined, roundSeq: number) {
    const ctx = context()
    if (!ctx) return
    try {
      syncError.value = ''
      if (oldEntry?.throwId) await deleteThrow(oldEntry.throwId)
      await ensureRound(roundSeq)
      const roundId = roundIdBySeq.value[roundSeq]
      if (!roundId) {
        syncError.value = 'This round does not exist on the server.'
        return
      }
      entry.throwId = await submitThrow({
        playerId: player === 1 ? ctx.player1Id : ctx.player2Id,
        roundId,
        matchId: matchId.value,
        eventId: ctx.eventId,
        points: entry.value,
        isDrop: !!entry.drop,
        clutchCalled: !!entry.clutch,
      })
    } catch (e) {
      console.error(`Failed to save a throw for round ${roundSeq} of match ${matchId.value}`, e)
      syncError.value = 'Score was not saved to the server.'
    }
  }

  /** Persist a Tie Breaker throw into `attempt` (from 1) on the Match; `entry.throwId` is set once saved. */
  function saveTiebreakThrow(entry: ScoreEntry, player: PlayerSide, attempt: number): Promise<void> {
    const ctx = context()
    if (!ctx) return Promise.resolve()
    const id = matchId.value
    tiebreakSaves = tiebreakSaves.then(async () => {
      try {
        entry.throwId = await submitThrow({
          playerId: player === 1 ? ctx.player1Id : ctx.player2Id,
          tieBreakerAttempt: attempt,
          matchId: id,
          eventId: ctx.eventId,
          points: entry.value,
          isDrop: !!entry.drop,
          clutchCalled: !!entry.clutch,
        })
      } catch (e) {
        console.error(`Failed to save a Tie Breaker throw in attempt ${attempt} of match ${id}`, e)
        syncError.value = apiErrorMessage(e, 'Tie Breaker score was not saved to the server.')
      }
    })
    return tiebreakSaves
  }

  /** Delete a cleared score's throw without waiting. */
  function removeThrow(old: Slot | undefined) {
    if (!context() || !old?.throwId) return
    const throwId = old.throwId
    deleteThrow(throwId).catch(e => {
      console.error(`Failed to delete throw ${throwId}`, e)
      syncError.value = 'Score was not removed on the server.'
    })
  }

  /**
   * Load an event match's rounds, throws and Tie Breaker. `restore` rebuilds
   * local state from them and returns the live round number, which is then
   * made to exist on the server.
   */
  async function load(
    ctx: MatchContext,
    restore: (throws: ApiThrow[], roundIdBySeq: Record<number, string>, tieBreaker: ApiTieBreakerAttempt[]) => number,
  ) {
    try {
      const [rounds, throws, match] = await Promise.all([
        getRoundsByMatch(ctx.matchId),
        getThrows({ matchId: ctx.matchId }),
        getMatch(ctx.matchId),
      ])
      const map: Record<number, string> = {}
      for (const r of rounds) map[r.sequence] = r.round_id
      roundIdBySeq.value = map
      const liveRound = restore(throws, roundIdBySeq.value, match.tie_breaker ?? [])
      await ensureRound(liveRound)
    } catch (e) {
      console.error(`Failed to load match ${ctx.matchId} from the server`, e)
      syncError.value = 'Could not sync this match with the server.'
    }
  }

  /** Finish the event match and release its lock. Resolves true on success. */
  async function finish(): Promise<boolean> {
    finishing.value = true
    syncError.value = ''
    try {
      await finishMatch(matchId.value)
      await releaseMatch(matchId.value)
      return true
    } catch (e) {
      console.error(`Failed to finish match ${matchId.value}`, e)
      syncError.value = apiErrorMessage(e, 'Failed to finish the match.')
      return false
    } finally {
      finishing.value = false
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
    finishing,
    clear,
    ensureRound,
    startRoundInBackground,
    saveThrow,
    saveTiebreakThrow,
    removeThrow,
    load,
    finish,
    leave,
  }
}

export type MatchSync = ReturnType<typeof useMatchSync>
