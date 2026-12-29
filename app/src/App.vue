<script setup lang="ts">
  import { ref, nextTick, computed, onMounted, useTemplateRef } from 'vue'
  import { getEvent, getMatch, isSignedIn } from './api'
  import { readAppLocation, setAppLocation } from './appLocation'
  import { lockForScoring } from './matchLock'
  import ScoreBoard from './components/ScoreBoard.vue'
  import AppHeader from './components/AppHeader.vue'
  import TvLaneView from './components/TvLaneView.vue'
  import InviteView from './components/InviteView.vue'
  import TournamentBoard from './components/TournamentBoard.vue'
  import { displayPlayer } from './roster'
  import { arenaLabel, laneLabel } from './venue'
  import { useEventsModal } from './composables/useEventsModal'
  import { readDisplayRoute } from './displayRoute'
  import type { ApiEvent } from './api'
  import type { MatchContext, SelectMatchPayload } from './match'
  import { DEFAULT_RULESET, RULESET_CHOICES, rulesetOrDefault, type Ruleset } from './scoring/rules'
  import { defaultRuleset, startOnDefault } from './defaultRuleset'
  import { matchSettingsRuleset } from './matchSettings'

  const displayRoute = readDisplayRoute()

  const totalRounds = ref(3)
  const player1Name = ref('Player 1')
  const player2Name = ref('Player 2')
  // The Ruleset of the Match on the scoring screen
  const ruleset = ref<Ruleset>(DEFAULT_RULESET)
  const matchContext = ref<MatchContext | null>(null)
  // The Match on the scoring screen is done: the next one is a new Casual Match
  const scoreboardDone = ref(false)
  // Neither applied in Match Settings nor replaced by an Event's Match: the
  // Casual Match the scoring screen opens on, which takes the User's default
  let firstCasualMatch = true
  const activeGroup = ref<ApiEvent | null>(null)

  const showConfig = ref(true)
  const configRounds = ref(3)
  const configP1 = ref('Player 1')
  const configP2 = ref('Player 2')
  const configRuleset = ref<Ruleset>(DEFAULT_RULESET)

  const settingsRuleset = computed(() => matchSettingsRuleset({
    groupRuleset: activeGroup.value ? rulesetOrDefault(activeGroup.value.ruleset) : null,
    scoreboardRuleset: ruleset.value,
    scoreboard: matchContext.value?.eventId ? 'event' : scoreboardDone.value ? 'done' : 'casual',
  }))
  // With an Event active (an Event picked in the header, or one of its Matches on the
  // scoring screen) Match Settings shows the Event's Ruleset and can't change it
  const eventRuleset = computed(() => settingsRuleset.value.setByEvent ? settingsRuleset.value.ruleset : null)

  function seedConfigRuleset() {
    const shown = settingsRuleset.value.ruleset
    if (shown !== null) configRuleset.value = shown
    else void startOnDefault(configRuleset)
  }

  const rosterPlayers = computed(() => activeGroup.value?.players ?? [])
  const useRosterPicker = computed(() => rosterPlayers.value.length >= 2)

  const scoreboard = useTemplateRef('scoreboard')
  const { openEvents } = useEventsModal()

  function onSelectGroup(group: ApiEvent | null) {
    activeGroup.value = group
    seedConfigRuleset()
    const [first, second] = group?.players ?? []
    if (first !== undefined && second !== undefined) {
      configP1.value = first
      configP2.value = second
      player1Name.value = first
      player2Name.value = second
    }
  }

  function openConfig() {
    configRounds.value = totalRounds.value
    configP1.value = player1Name.value
    configP2.value = player2Name.value
    // A change goes through Apply & Reset
    seedConfigRuleset()
    showConfig.value = true
  }

  function applyConfig() {
    const nextRuleset = eventRuleset.value ?? configRuleset.value
    matchContext.value = null
    setAppLocation(null)
    totalRounds.value = configRounds.value
    player1Name.value = configP1.value || 'Player 1'
    player2Name.value = configP2.value || 'Player 2'
    ruleset.value = nextRuleset
    scoreboardDone.value = false
    firstCasualMatch = false
    showConfig.value = false
    nextTick(() => scoreboard.value?.resetGame())
  }

  function onSelectMatch({ match, event, arenaLabel: matchArenaLabel }: SelectMatchPayload) {
    // EventDetail refuses to lock a match until both players are decided
    if (!match.player_1_id || !match.player_2_id) {
      console.error('Selected match has an undecided player; not opening it', match)
      return
    }
    const roster = event?.roster ?? []
    player1Name.value = displayPlayer(match.player_1_id, roster)
    player2Name.value = displayPlayer(match.player_2_id, roster)
    totalRounds.value = match.rounds_per_match
    ruleset.value = rulesetOrDefault(match.ruleset)
    scoreboardDone.value = false
    firstCasualMatch = false
    matchContext.value = {
      matchId: match.match_id,
      eventId: match.event_id,
      player1Id: match.player_1_id,
      player2Id: match.player_2_id,
      roster,
      eventName: event?.event_name ?? '',
      arenaIds: event?.arena_ids ?? [],
      arenaLabel: matchArenaLabel ?? '',
      laneId: match.arena_id ?? null,
      options: {
        tiebreakers: event?.tiebreakers ?? true,
        outOfReach: event?.out_of_reach ?? false,
        playAllRounds: event?.play_all_rounds ?? true,
      },
      bracket: match.match_type === 'bracket',
      isFinished: match.is_finished,
    }
    showConfig.value = false
    // A refresh comes back to this match
    setAppLocation({ kind: 'match', matchId: match.match_id })
  }

  // After a refresh: back to the event or match that was on screen. A match
  // another device has taken in the meantime opens its event instead.
  async function restoreLocation() {
    const where = readAppLocation()
    if (!where || !isSignedIn() || displayRoute.kind !== 'app') return
    if (where.kind === 'event') {
      showConfig.value = false
      openEvents(where.eventId)
      return
    }
    try {
      const match = await getMatch(where.matchId)
      const event = match.event_id ? await getEvent(match.event_id) : null
      const lock = await lockForScoring(match.match_id, false)
      if (lock.status === 'locked') {
        onSelectMatch({ match: lock.match, event, arenaLabel: laneLabel(lock.match.arena_id) })
      } else if (event) {
        showConfig.value = false
        openEvents(event.event_id)
      }
    } catch (e) {
      console.warn('Could not reopen the match from the last visit', e)
      setAppLocation(null)
    }
  }

  // The scoring screen opens on a new Casual Match: it starts on the User's default
  async function startFirstCasualMatch() {
    ruleset.value = defaultRuleset.value
    await startOnDefault(configRuleset)
    // Once Staff are scoring it, the Casual Match keeps the Ruleset it has
    if (firstCasualMatch && showConfig.value) ruleset.value = defaultRuleset.value
  }

  onMounted(() => {
    if (displayRoute.kind !== 'app') return
    void startFirstCasualMatch()
    void restoreLocation()
  })

  // Keep what is already on screen in step with a rename or other roster edit
  function onRosterChanged(event: ApiEvent) {
    if (activeGroup.value?.event_id === event.event_id) activeGroup.value = event
    const context = matchContext.value
    if (!context || context.eventId !== event.event_id) return
    context.roster = event.roster
    player1Name.value = displayPlayer(context.player1Id, event.roster)
    player2Name.value = displayPlayer(context.player2Id, event.roster)
  }

  // One of its Matches may be on the scoring screen, behind the Events list
  function onEventDeleted(eventId: string) {
    if (matchContext.value?.eventId !== eventId) return
    matchContext.value = null
    scoreboardDone.value = true
  }

  function onMatchDone() {
    const eventId = matchContext.value?.eventId ?? null
    matchContext.value = null
    scoreboardDone.value = true
    setAppLocation(null)
    if (eventId) {
      openEvents(eventId)
    } else {
      openConfig()
    }
  }
</script>

<template>
  <TvLaneView v-if="displayRoute.kind === 'tv'" :laneUuid="displayRoute.laneUuid" />
  <TournamentBoard v-else-if="displayRoute.kind === 'board'" :eventId="displayRoute.eventId" />
  <InviteView v-else-if="displayRoute.kind === 'invite'" :invite="displayRoute.invite" />
  <div v-else class="page">
    <AppHeader
      :title="matchContext?.eventName ?? ''"
      :titleEventId="matchContext?.eventId ?? null"
      :titleLane="laneLabel(matchContext?.laneId)"
      @openConfig="openConfig"
      @selectMatch="onSelectMatch"
      @selectGroup="onSelectGroup"
      @rosterChanged="onRosterChanged"
      @eventDeleted="onEventDeleted"
    />

    <div class="content">
      <ScoreBoard
        ref="scoreboard"
        :player1Name="player1Name"
        :player2Name="player2Name"
        :totalRounds="totalRounds"
        :matchContext="matchContext"
        :ruleset="ruleset"
        @requestConfig="openConfig"
        @matchDone="onMatchDone"
      />
    </div>

    <Teleport to="body">
      <div v-if="showConfig" class="modal-overlay">
        <div class="modal" role="dialog" aria-labelledby="match-settings-title">
          <button type="button" class="modal-close" aria-label="Close" @click="showConfig = false">✕</button>
          <h2 id="match-settings-title" class="modal-title">Match Settings</h2>

          <p v-if="activeGroup" class="modal-group-note">
            Group: {{ activeGroup.event_name }}
            <span v-if="activeGroup.checkfront_booking_code">({{ activeGroup.checkfront_booking_code }})</span>
            <span v-if="activeGroup.arena_ids?.length"> · {{ arenaLabel(activeGroup.arena_ids) }}</span>
          </p>

          <label class="modal-label" for="config-p1">Player 1 Name</label>
          <select v-if="useRosterPicker" id="config-p1" class="modal-input" v-model="configP1">
            <option v-for="name in rosterPlayers" :key="`p1-${name}`" :value="name">{{ name }}</option>
          </select>
          <input v-else id="config-p1" class="modal-input" v-model="configP1" placeholder="Player 1" />

          <label class="modal-label" for="config-p2">Player 2 Name</label>
          <select v-if="useRosterPicker" id="config-p2" class="modal-input" v-model="configP2">
            <option v-for="name in rosterPlayers" :key="`p2-${name}`" :value="name">{{ name }}</option>
          </select>
          <input v-else id="config-p2" class="modal-input" v-model="configP2" placeholder="Player 2" />

          <label class="modal-label" for="config-rounds">Number of Rounds</label>
          <input id="config-rounds" class="modal-input" type="number" v-model.number="configRounds" min="1" max="10" />

          <label class="modal-label" for="config-ruleset">Ruleset</label>
          <select id="config-ruleset" class="modal-input" v-model="configRuleset" :disabled="eventRuleset !== null" :aria-describedby="eventRuleset !== null ? 'config-ruleset-hint' : undefined">
            <option v-for="choice in RULESET_CHOICES" :key="choice.value" :value="choice.value">{{ choice.name }}</option>
          </select>
          <p v-if="eventRuleset !== null" id="config-ruleset-hint" class="modal-field-hint">Set by the Event.</p>

          <p class="modal-warning">Applying settings will reset the current match.</p>

          <div class="modal-actions">
            <button class="modal-cancel" @click="showConfig = false">Cancel</button>
            <button class="modal-submit" @click="applyConfig">Apply & Reset</button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<style>
.page {
  display: flex;
  flex-direction: column;
  min-height: 100vh;
  box-sizing: border-box;
}

.content {
  max-width: 1280px;
  width: 100%;
  margin: 0 auto;
  padding: clamp(12px, 3vw, 20px);
  display: flex;
  flex-direction: column;
  gap: 20px;
  flex: 1;
}

.modal-group-note {
  margin: 0 0 12px;
  font-size: 0.85rem;
  color: #93c5fd;
}

.modal-field-hint {
  margin: 4px 0 0;
  font-size: 0.75rem;
  color: var(--color-muted);
}
</style>
