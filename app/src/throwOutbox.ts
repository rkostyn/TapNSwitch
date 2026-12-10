// Throw saves (submit, edit, delete) that have not reached the server yet.
// Venue Wi-Fi drops requests, so every save goes through here: it is kept in
// localStorage (surviving a reload), sent in order and one at a time per Match,
// and retried with backoff until the server answers. The client-minted
// throw_id and round_id make a retry safe: the server stores each once.
//
// The scoring screen marks a Throw still in the outbox as unsaved, and a Match
// can't be finished while it has any. A save the server refuses is dropped,
// with the server's reason as the Match's problem, and counted (`refusals`)
// so the scoring screen can show what the server has instead.

import { shallowRef } from 'vue'
import {
  apiErrorMessage,
  deleteThrow,
  editThrow,
  errorStatus,
  startRound,
  submitThrow,
  type ApiThrow,
  type ApiTieBreakerAttempt,
} from './api'

const STORAGE_KEY = 'tapnswitch.outbox'
/** Wait before the first retry; each later retry waits twice as long, up to RETRY_MAX_MS. */
export const RETRY_FIRST_MS = 1000
const RETRY_MAX_MS = 30_000
// Answers a retry can't change: the server refused this save for good
const REFUSED = new Set([400, 404, 409, 422])
const RETRYING = 'Scores not saved yet. Retrying…'
const REFUSED_MESSAGE = 'The server refused a score, so it was not saved.'

interface Score {
  points: number
  clutch: boolean
  drop: boolean
}

export type OutboxEntry =
  | ({
      // A Throw in Round `roundSeq`, or with `tieBreakerAttempt` (from 1) in that Tie Breaker attempt
      kind: 'submit'; matchId: string; throwId: string; roundSeq: number; tieBreakerAttempt?: number
      player1Id: string; player2Id: string; playerId: string; eventId: string | null
    } & Score)
  | ({ kind: 'edit'; matchId: string; throwId: string } & Score)
  | { kind: 'delete'; matchId: string; throwId: string }

function readStorage(): OutboxEntry[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    const parsed: unknown = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed) ? parsed : []
  } catch {
    return []
  }
}

function writeStorage(entries: OutboxEntry[]) {
  try {
    if (entries.length) localStorage.setItem(STORAGE_KEY, JSON.stringify(entries))
    else localStorage.removeItem(STORAGE_KEY)
  } catch {
    // Private mode or a full disk: the outbox still works until a reload
  }
}

export function createThrowOutbox() {
  const entries = shallowRef<OutboxEntry[]>(readStorage())
  // Per Match: why its saves are not going through, while they aren't
  const problems = shallowRef<Record<string, string>>({})
  // Per Match: how many of its saves the server has refused
  const refused = shallowRef<Record<string, number>>({})
  const running = new Set<string>()
  const timers = new Map<string, ReturnType<typeof setTimeout>>()
  const attempts = new Map<string, number>()
  // Rounds by `${matchId}:${sequence}`: known round_ids, ids minted for a
  // create (reused on retry), and creates in flight (shared by concurrent saves)
  const rounds = new Map<string, string>()
  const minted = new Map<string, string>()
  const creating = new Map<string, Promise<string>>()
  // Bumped by reload(), so work started before it stops touching state
  let generation = 0
  let listening = false

  function setEntries(next: OutboxEntry[]) {
    entries.value = next
    writeStorage(next)
  }

  function setProblem(matchId: string, message: string | null) {
    const next = { ...problems.value }
    if (message) next[matchId] = message
    else delete next[matchId]
    problems.value = next
  }

  /** Add a save and start sending it. */
  function enqueue(entry: OutboxEntry) {
    setEntries([...entries.value, entry])
    void drain(entry.matchId)
  }

  /** Saves of `matchId` not yet on the server, oldest first. */
  function pending(matchId: string): OutboxEntry[] {
    return entries.value.filter(e => e.matchId === matchId)
  }

  /** A Throw has a save waiting in the outbox. */
  function isUnsaved(throwId: string | undefined): boolean {
    return !!throwId && entries.value.some(e => e.throwId === throwId)
  }

  /** Why `matchId`'s saves are not going through, if they aren't. */
  function problem(matchId: string): string {
    return problems.value[matchId] ?? ''
  }

  /** How many of `matchId`'s saves the server has refused; it goes up with each one. */
  function refusals(matchId: string): number {
    return refused.value[matchId] ?? 0
  }

  /** The server's round_id for a Match's Round, creating the Round if needed. */
  function roundFor(matchId: string, sequence: number, player1Id: string, player2Id: string): Promise<string> {
    const key = `${matchId}:${sequence}`
    const known = rounds.get(key)
    if (known) return Promise.resolve(known)
    const inFlight = creating.get(key)
    if (inFlight) return inFlight
    let roundId = minted.get(key)
    if (!roundId) {
      roundId = crypto.randomUUID()
      minted.set(key, roundId)
    }
    const created = startRound(matchId, player1Id, player2Id, sequence, roundId)
      .then(round => {
        rounds.set(key, round.round_id)
        return round.round_id
      })
      .finally(() => creating.delete(key))
    creating.set(key, created)
    return created
  }

  /** Record the Rounds the server has for a Match (round sequence -> round_id). */
  function rememberRounds(matchId: string, roundIdBySeq: Record<number, string>) {
    for (const [seq, roundId] of Object.entries(roundIdBySeq)) rounds.set(`${matchId}:${seq}`, roundId)
  }

  async function send(entry: OutboxEntry) {
    if (entry.kind === 'submit' && entry.tieBreakerAttempt) {
      await submitThrow({
        throwId: entry.throwId, playerId: entry.playerId, tieBreakerAttempt: entry.tieBreakerAttempt,
        matchId: entry.matchId, eventId: entry.eventId, points: entry.points, isDrop: entry.drop, clutchCalled: entry.clutch,
      })
    } else if (entry.kind === 'submit') {
      const roundId = await roundFor(entry.matchId, entry.roundSeq, entry.player1Id, entry.player2Id)
      await submitThrow({
        throwId: entry.throwId, playerId: entry.playerId, roundId, matchId: entry.matchId, eventId: entry.eventId,
        points: entry.points, isDrop: entry.drop, clutchCalled: entry.clutch,
      })
    } else if (entry.kind === 'edit') {
      await editThrow(entry.throwId, { points: entry.points, isDrop: entry.drop, clutchCalled: entry.clutch })
    } else {
      await deleteThrow(entry.throwId)
    }
  }

  // Send a Match's saves in order, one at a time, until none are left or one fails
  async function drain(matchId: string) {
    if (running.has(matchId)) return
    running.add(matchId)
    const gen = generation
    try {
      for (;;) {
        const next = entries.value.find(e => e.matchId === matchId)
        if (!next) return
        try {
          await send(next)
        } catch (e) {
          if (gen !== generation) return
          const status = errorStatus(e)
          if (status !== undefined && REFUSED.has(status)) {
            // A delete of a Throw already gone is done; anything else is lost
            console.error(`The server refused a ${next.kind} of Throw ${next.throwId}`, e)
            setEntries(entries.value.filter(x => x !== next))
            if (next.kind !== 'delete' || status !== 404) {
              setProblem(matchId, apiErrorMessage(e, REFUSED_MESSAGE))
              refused.value = { ...refused.value, [matchId]: refusals(matchId) + 1 }
            }
            continue
          }
          console.warn(`Could not ${next.kind} Throw ${next.throwId}; retrying`, e)
          setProblem(matchId, RETRYING)
          scheduleRetry(matchId)
          return
        }
        if (gen !== generation) return
        attempts.delete(matchId)
        if (problem(matchId) === RETRYING) setProblem(matchId, null)
        setEntries(entries.value.filter(x => x !== next))
      }
    } finally {
      if (gen === generation) running.delete(matchId)
    }
  }

  function scheduleRetry(matchId: string) {
    const n = attempts.get(matchId) ?? 0
    attempts.set(matchId, n + 1)
    clearTimeout(timers.get(matchId))
    timers.set(matchId, setTimeout(() => {
      timers.delete(matchId)
      void drain(matchId)
    }, Math.min(RETRY_MAX_MS, RETRY_FIRST_MS * 2 ** n)))
  }

  /** Send every Match's waiting saves: on start-up, and whenever the network returns. */
  function resume() {
    if (!listening && typeof window !== 'undefined') {
      listening = true
      window.addEventListener('online', resume)
    }
    for (const matchId of new Set(entries.value.map(e => e.matchId))) void drain(matchId)
  }

  /**
   * The server's Throws of a Match with its waiting saves applied, so a Match
   * reopened before they are delivered still shows them. A Round not yet on
   * the server gets a stand-in round_id.
   */
  function overlay(matchId: string, throws: ApiThrow[], roundIdBySeq: Record<number, string>) {
    const roundIds = { ...roundIdBySeq }
    let shown = [...throws]
    pending(matchId).forEach((e, i) => {
      if (e.kind === 'submit' && e.tieBreakerAttempt) {
        return // see overlayTieBreaker
      } else if (e.kind === 'submit') {
        // A submit whose answer was lost is already on the server
        if (shown.some(t => t.throw_id === e.throwId)) return
        const roundId = (roundIds[e.roundSeq] ??= `unsaved-round-${e.roundSeq}`)
        shown.push({
          throw_id: e.throwId, round_id: roundId, match_id: matchId, event_id: e.eventId, player_id: e.playerId,
          points: e.points, clutch_called: e.clutch, is_drop: e.drop,
          // After every saved Throw ('~' sorts after any ISO time), in the order they were made
          timestamp: `~${String(i).padStart(6, '0')}`,
        })
      } else if (e.kind === 'edit') {
        shown = shown.map(t => (t.throw_id === e.throwId ? { ...t, points: e.points, clutch_called: e.clutch, is_drop: e.drop } : t))
      } else {
        shown = shown.filter(t => t.throw_id !== e.throwId)
      }
    })
    return { throws: shown, roundIdBySeq: roundIds }
  }

  /**
   * The server's Tie Breaker attempts of a Match with its waiting Tie Breaker
   * Throws added, each into its attempt (opening it if the server has not
   * yet), so a Match reopened before they are delivered still shows them.
   */
  function overlayTieBreaker(matchId: string, attempts: ApiTieBreakerAttempt[]): ApiTieBreakerAttempt[] {
    const shown = attempts.map(a => ({ ...a, throws: [...a.throws] }))
    for (const e of pending(matchId)) {
      if (e.kind !== 'submit' || !e.tieBreakerAttempt) continue
      // A submit whose answer was lost is already on the server
      if (shown.some(a => a.throws.some(t => t.throw_id === e.throwId))) continue
      const index = e.tieBreakerAttempt - 1
      // The server works out an opened attempt's phase; the Client replays the attempts for its own
      while (shown.length <= index) shown.push({ phase: 'bull', throws: [] })
      shown[index]!.throws.push({
        throw_id: e.throwId, player_id: e.playerId, points: e.points, clutch_called: e.clutch, is_drop: e.drop,
        timestamp: `~${e.throwId}`,
      })
    }
    return shown
  }

  /** Start over from what localStorage holds, as a page reload does. */
  function reload() {
    generation++
    for (const timer of timers.values()) clearTimeout(timer)
    timers.clear()
    running.clear()
    attempts.clear()
    rounds.clear()
    minted.clear()
    creating.clear()
    problems.value = {}
    refused.value = {}
    entries.value = readStorage()
  }

  return { enqueue, pending, isUnsaved, problem, refusals, roundFor, rememberRounds, resume, overlay, overlayTieBreaker, reload }
}

/** The outbox this Client uses. */
export const throwOutbox = createThrowOutbox()
