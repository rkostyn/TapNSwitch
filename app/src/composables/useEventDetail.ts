// One event's data and actions for EventDetail: loading the event and its
// matches, the roster (add/remove/late), group-stage config and generation,
// swiss scores, the bracket, per-match rounds, opening a match (with lock
// takeover), switching the event type, and closing or deleting the event. Every action shares one busy flag and one
// error message, shown in EventDetail's error banner.

import { computed, ref } from 'vue'
import {
  addPlayer,
  apiErrorMessage,
  deleteEvent,
  errorStatus,
  finishEvent,
  generateBracket,
  generateSwissMatches,
  generateSwissScores,
  pairNextSwissRound,
  getEvent,
  getMatchesByEvent,
  getStandings,
  getThrows,
  playerLeaves,
  removedNameChoice,
  removePlayer,
  renamePlayer,
  returnPlayer,
  setEventType,
  setPlayerLate,
  unfinishedMatches,
  updateMatchRounds,
  updateSwissConfig,
  type ApiEvent,
  type ApiMatch,
  type EventType,
  type RemovedNameChoice,
  type SwissStanding,
} from '../api'
import { isDelayedByLate, matchLabel, sortForMatchList } from '../eventMatches'
import { getOrCreateClientId } from '../clientId'
import { eventTypeOf, eventTypeRules, pairingStyleOf } from '../eventType'
import { lockForScoring } from '../matchLock'
import type { SelectMatchPayload } from '../match'
import type { PairingStyle } from '../config'
import { laneLabel } from '../venue'
import { rememberLane } from '../deviceLane'

export interface EventDetailHooks {
  /** After every successful event load (initial and after regeneration). */
  onLoaded: (event: ApiEvent) => void
  /** A match has been locked for this device and should open on the scoreboard. */
  onMatchSelected: (payload: SelectMatchPayload) => void
  /** A thrower was added, renamed, left or removed. */
  onRosterChanged: (event: ApiEvent) => void
  /** The event has been closed. */
  onClosed: () => void
  /** The event has been deleted, here or on another Client. */
  onDeleted: () => void
}

export function useEventDetail(eventId: () => string, hooks: EventDetailHooks) {
  const event = ref<ApiEvent | null>(null)
  const matches = ref<ApiMatch[]>([])
  const loading = ref(true)
  const error = ref('')
  const busy = ref(false)

  // Roster and group-stage form
  const newPlayer = ref('')
  // The name being added is a Removed Player's: bring them back, or add someone new?
  const removedChoice = ref<RemovedNameChoice & { name: string } | null>(null)
  const pairingStyle = ref<PairingStyle>('round_robin')
  const configMatches = ref(2)
  const configRounds = ref(3)
  // After Swiss matches exist, adding a player re-opens the generate controls so
  // the schedule can be rebuilt to include them.
  const needsRegen = ref(false)

  // Bracket prompt
  const showBracketPrompt = ref(false)
  const bracketRounds = ref(3)
  // How many of the top of the standings go through; null: everyone
  const bracketPlayers = ref<number | null>(null)
  // Quarterfinals, semifinals and final; null: as the rest
  const bracketFinalsRounds = ref<number | null>(null)

  // What deleting the event would lose, while Staff are asked
  const deleting = ref<{ scoredMatches: number; openElsewhere: number } | null>(null)

  // Takeover state: a match another device holds, awaiting override confirmation
  const takeover = ref<{ match: ApiMatch; lockedBy: string } | null>(null)

  const latePlayers = computed(() => event.value?.late_players ?? [])
  const swissMatches = computed(() => matches.value.filter(m => m.match_type === 'swiss'))
  const sortedSwissMatches = computed(() => sortForMatchList(swissMatches.value, latePlayers.value))
  const lateMatch = (m: ApiMatch) => isDelayedByLate(m, latePlayers.value)
  const bracketMatches = computed(() => matches.value.filter(m => m.match_type === 'bracket'))
  const swissGenerated = computed(() => !!event.value?.swiss_generated_at)
  const bracketGenerated = computed(() => !!event.value?.bracket_generated_at)
  // Worked out live by the API once Generate Scores has run (null before):
  // Generate Scores' stored copy goes stale when a Throw is edited
  const standings = ref<SwissStanding[] | null>(null)

  // Type-dependent choices (default style, toggle order, hints), following the
  // event's own type, so they update when staff switch it.
  const eventType = computed<EventType>(() => eventTypeOf(event.value))
  const rules = computed(() => eventTypeRules(eventType.value))
  // The API refuses a type change (409) once matches or a bracket exist
  const canChangeType = computed(() =>
    !!event.value
    && !event.value.is_finished
    && !swissGenerated.value
    && !bracketGenerated.value
    && matches.value.length === 0,
  )

  // Show the event's stored group-stage settings in the form
  function applyStoredConfig(loaded: ApiEvent) {
    pairingStyle.value = pairingStyleOf(loaded)
    configMatches.value = loaded.swiss_matches_per_player
    configRounds.value = loaded.swiss_rounds_per_match
  }

  async function load() {
    loading.value = true
    error.value = ''
    try {
      const loaded = await getEvent(eventId())
      event.value = loaded
      applyStoredConfig(loaded)
      hooks.onLoaded(loaded)
    } catch (e) {
      console.error(`Failed to load event ${eventId()}`, e)
      event.value = null
      error.value = errorStatus(e) === 404 ? 'This event no longer exists.' : 'Failed to load event.'
      loading.value = false
      return
    }
    try {
      matches.value = await getMatchesByEvent(eventId())
    } catch (e) {
      // Still show the event; the match list is just empty until a reload works
      console.error(`Failed to load matches for event ${eventId()}`, e)
      matches.value = []
      error.value = 'Could not load this event\'s matches.'
    }
    await loadStandings()
    loading.value = false
  }

  async function loadStandings() {
    if (event.value?.swiss_standings == null) {
      standings.value = null
      return
    }
    try {
      standings.value = await getStandings(eventId())
    } catch (e) {
      console.error(`Failed to load standings for event ${eventId()}`, e)
      standings.value = null
      error.value ||= 'Could not load the standings.'
    }
  }

  async function run(action: () => Promise<void>, fallback: string) {
    error.value = ''
    busy.value = true
    try {
      await action()
    } catch (e) {
      console.error(fallback, e)
      error.value = apiErrorMessage(e, fallback)
    } finally {
      busy.value = false
    }
  }

  // The schedule may no longer match the roster: offer to update it
  function offerRegen() {
    if (swissGenerated.value && !bracketGenerated.value) needsRegen.value = true
  }

  function rosterChanged(updated: ApiEvent) {
    event.value = updated
    hooks.onRosterChanged(updated)
  }

  // Change who is playing. Another Client's first Throw may have locked the
  // Players since this one loaded the Event, so a refusal reloads it: the
  // buttons then show the lock.
  async function changePlayers(change: () => Promise<void>, fallback: string) {
    await run(async () => {
      try {
        await change()
      } catch (e) {
        if (errorStatus(e) === 409) event.value = await getEvent(eventId()).catch(() => event.value)
        throw e
      }
    }, fallback)
  }

  async function submitAddPlayer(asNew = false) {
    const name = newPlayer.value.trim()
    if (!name) return
    await changePlayers(async () => {
      try {
        rosterChanged(await addPlayer(eventId(), name, asNew))
      } catch (e) {
        const choice = removedNameChoice(e)
        if (!choice) throw e
        removedChoice.value = { ...choice, name }
        return
      }
      removedChoice.value = null
      newPlayer.value = ''
      offerRegen()
    }, 'Failed to add player.')
  }

  // Resolves true on success, so the edit panel knows whether to close
  async function renameEventPlayer(playerId: string, name: string): Promise<boolean> {
    let renamed = false
    await run(async () => {
      rosterChanged(await renamePlayer(eventId(), playerId, name))
      renamed = true
    }, 'Failed to rename player.')
    return renamed
  }

  // Leaving or removing also changes matches, so reload them (without the
  // full-screen loading state, which would collapse the player list)
  async function depart(action: typeof playerLeaves, playerId: string, fallback: string) {
    await changePlayers(async () => {
      rosterChanged(await action(eventId(), playerId))
      matches.value = await getMatchesByEvent(eventId())
      await loadStandings()
      offerRegen()
    }, fallback)
  }

  const leaveEarly = (playerId: string) => depart(playerLeaves, playerId, 'Failed to update player.')
  const removeFromEvent = (playerId: string) => depart(removePlayer, playerId, 'Failed to remove player.')

  // Bring back someone who left early or was removed, under the same id
  async function bringBack(playerId: string) {
    await changePlayers(async () => {
      rosterChanged(await returnPlayer(eventId(), playerId))
      if (removedChoice.value) newPlayer.value = ''
      removedChoice.value = null
      await loadStandings()
      offerRegen()
    }, 'Failed to bring the player back.')
  }

  async function toggleLate(playerId: string) {
    if (!event.value) return
    const late = !event.value.late_players.includes(playerId)
    await run(async () => {
      event.value = await setPlayerLate(eventId(), playerId, late)
    }, 'Failed to update player.')
  }

  async function saveConfigAndGenerate() {
    await run(async () => {
      event.value = await updateSwissConfig(
        eventId(), configMatches.value, configRounds.value, pairingStyle.value,
      )
      await generateSwissMatches(eventId())
      needsRegen.value = false
      await load()
    }, 'Failed to generate matches.')
  }

  // Roster changed after generation: rebuild the schedule (before any scores) or
  // append matches for late entrants (after). Config is left as-is.
  async function regenerateMatches() {
    await run(async () => {
      await generateSwissMatches(eventId())
      needsRegen.value = false
      await load()
    }, 'Failed to update matches.')
  }

  // Swiss: which round is in play, and whether the next can be paired yet
  const swissRound = computed(() => event.value?.swiss_round ?? 0)
  const swissRounds = computed(() => event.value?.swiss_matches_per_player ?? 0)
  const roundMatchesLeft = computed(() =>
    swissMatches.value.filter(m => m.swiss_round === swissRound.value && !m.is_finished).length,
  )
  const canPairNextRound = computed(() =>
    swissRound.value > 0 && swissRound.value < swissRounds.value && !bracketGenerated.value,
  )

  // Staff are asked first when the Swiss Round still has Matches open
  async function pairNextRound() {
    const left = roundMatchesLeft.value
    if (left && !window.confirm(
      `${left} ${left === 1 ? 'Match' : 'Matches'} in Swiss Round ${swissRound.value} ${left === 1 ? "isn't" : "aren't"} finished. `
      + `Pair Swiss Round ${swissRound.value + 1} anyway? Open Matches can still be played and count once finished.`,
    )) return
    await run(async () => {
      await pairNextSwissRound(eventId(), left > 0)
      await load()
    }, 'Failed to pair the next Swiss Round.')
  }

  // Run a step that closes Pool Play. The API counts the Matches still
  // unfinished, as another Client may have finished some since this one loaded
  // them; Staff are asked before it goes ahead.
  async function closePoolPlay(step: (force: boolean) => Promise<void>, question: string) {
    try {
      await step(false)
    } catch (e) {
      const left = unfinishedMatches(e)
      if (left === null) throw e
      if (!window.confirm(`${left} Pool Play ${left === 1 ? "Match isn't" : "Matches aren't"} finished. ${question}`)) return
      await step(true)
    }
  }

  async function generateScores() {
    await run(() => closePoolPlay(async force => {
      standings.value = await generateSwissScores(eventId(), force)
      event.value = await getEvent(eventId())
    }, 'Generate the standings anyway?'), 'Failed to generate swiss scores.')
  }

  async function confirmBracket() {
    await run(() => closePoolPlay(async force => {
      const players = bracketPlayers.value ? Math.round(bracketPlayers.value) : null
      const finals = bracketFinalsRounds.value ? Math.round(bracketFinalsRounds.value) : null
      await generateBracket(eventId(), bracketRounds.value, players, finals, force)
      showBracketPrompt.value = false
      await load()
    }, 'Generate the Bracket anyway?'), 'Failed to generate bracket.')
  }

  async function changeMatchRounds(match: ApiMatch, rounds: number) {
    await run(async () => {
      await updateMatchRounds(match.match_id, rounds)
      await load()
    }, 'Failed to update rounds.')
  }

  async function selectMatch(match: ApiMatch) {
    if (!match.player_1_id || !match.player_2_id) {
      error.value = 'Both players must be decided before this match can start.'
      return
    }
    // A finished match opens for editing its scores, once the coach confirms
    if (match.is_finished && !window.confirm(`${matchLabel(match, event.value?.roster ?? [])} is finished. Edit its scores?`)) return
    await acquire(match, false)
  }

  async function acquire(match: ApiMatch, force: boolean) {
    error.value = ''
    busy.value = true
    try {
      const result = await lockForScoring(match.match_id, force)
      if (result.status === 'held') {
        takeover.value = { match, lockedBy: result.lockedBy }
      } else {
        const locked = result.match
        // This iPad is now on that lane: its next visit here lists that lane first
        rememberLane(locked.arena_id)
        hooks.onMatchSelected({ match: locked, event: event.value, arenaLabel: laneLabel(locked.arena_id) })
      }
    } catch (e) {
      console.error(`Failed to lock match ${match.match_id}`, e)
      error.value = apiErrorMessage(e, 'Failed to select match.')
    } finally {
      busy.value = false
    }
  }

  async function confirmTakeover() {
    if (!takeover.value) return
    const match = takeover.value.match
    takeover.value = null
    await acquire(match, true)
  }

  // Standard <-> tournament, until matches are generated. The API resets the
  // pairing style to the new type's default, so the form follows the reply.
  async function changeEventType(type: EventType) {
    if (!event.value || type === eventType.value || !canChangeType.value) return
    error.value = ''
    busy.value = true
    try {
      const updated = await setEventType(eventId(), type)
      event.value = updated
      applyStoredConfig(updated)
    } catch (e) {
      console.error(`Failed to change event ${eventId()} to ${type}`, e)
      const conflict = errorStatus(e) === 409
      const message = apiErrorMessage(e, conflict
        ? 'Matches have already been generated, so the event type can no longer change.'
        : 'Failed to change the event type.')
      // A 409 means matches exist (likely generated on another device): reload
      // so the screen shows them and the type control locks, then explain.
      if (conflict) await load()
      error.value = message
    } finally {
      busy.value = false
    }
  }

  async function closeEvent() {
    await run(async () => {
      event.value = await finishEvent(eventId())
      hooks.onClosed()
    }, 'Failed to close the event.')
  }

  // First step of a delete: what it would lose, counted afresh as other Clients may be scoring
  async function askDelete() {
    await run(async () => {
      const [current, throws] = await Promise.all([getMatchesByEvent(eventId()), getThrows({ eventId: eventId() })])
      const clientId = getOrCreateClientId()
      deleting.value = {
        scoredMatches: new Set(throws.map(t => t.match_id)).size,
        openElsewhere: current.filter(m => m.is_locked && m.locked_by !== clientId).length,
      }
    }, 'Could not check what deleting the event would lose.')
  }

  async function confirmDelete() {
    deleting.value = null
    await run(async () => {
      try {
        await deleteEvent(eventId())
      } catch (e) {
        // Already deleted, on another Client or by a try whose answer was lost
        if (errorStatus(e) !== 404) throw e
      }
      hooks.onDeleted()
    }, 'Failed to delete the event.')
  }

  return {
    event,
    matches,
    loading,
    error,
    busy,
    newPlayer,
    pairingStyle,
    configMatches,
    configRounds,
    needsRegen,
    showBracketPrompt,
    bracketRounds,
    bracketPlayers,
    bracketFinalsRounds,
    takeover,
    sortedSwissMatches,
    lateMatch,
    bracketMatches,
    swissGenerated,
    bracketGenerated,
    standings,
    eventType,
    rules,
    canChangeType,
    load,
    submitAddPlayer,
    renameEventPlayer,
    leaveEarly,
    removeFromEvent,
    bringBack,
    removedChoice,
    toggleLate,
    saveConfigAndGenerate,
    regenerateMatches,
    generateScores,
    swissRound,
    swissRounds,
    roundMatchesLeft,
    canPairNextRound,
    pairNextRound,
    confirmBracket,
    changeMatchRounds,
    selectMatch,
    confirmTakeover,
    changeEventType,
    deleting,
    askDelete,
    confirmDelete,
    closeEvent,
  }
}
