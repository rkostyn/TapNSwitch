<script setup lang="ts">
  import { computed, ref, onMounted } from 'vue'
  import { getOrCreateClientId } from '../clientId'
  import { EVENT_TYPE_OPTIONS } from '../eventType'
  import { matchLabel, matchStatus } from '../eventMatches'
  import { holderLabel as lockHolderLabel } from '../matchLock'
  import { displayPlayer, listedPlayers } from '../roster'
  import { boardUrl } from '../displayRoute'
  import { rememberedLane } from '../deviceLane'
  import { bookingSourceLabel, type ApiEvent, type RemovedPlayer, type RosterPlayer } from '../api'
  import type { SelectMatchPayload } from '../match'
  import { laneLabel } from '../venue'
  import { rulesetTag } from '../scoring/rules'
  import { standingsColumns } from '../standingsColumns'
  import { useEventDetail } from '../composables/useEventDetail'
  import BracketView from './BracketView.vue'
  import ArenaChips from './ArenaChips.vue'

  const props = defineProps<{ eventId: string }>()
  const emit = defineEmits<{
    back: []
    selectMatch: [payload: SelectMatchPayload]
    rosterChanged: [event: ApiEvent]
    deleted: [eventId: string]
  }>()

  const clientId = getOrCreateClientId()
  const holderLabel = (lockedBy: string | null) => lockHolderLabel(lockedBy, clientId)

  // 'swiss' | 'bracket' — bracket becomes the default once it exists
  const activeTab = ref<'swiss' | 'bracket'>('swiss')

  // Players collapse out of the way once the swiss stage is generated, but
  // stay reachable so late arrivals can still be marked
  const playersCollapsed = ref(false)

  // Close-event confirmation
  const closing = ref(false)

  // Delete-event confirmation: what will be lost, then a final confirm
  const deleteStep = ref<'losses' | 'final'>('losses')

  const {
    event,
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
    closeEvent,
    deleting,
    askDelete,
    confirmDelete,
  } = useEventDetail(() => props.eventId, {
    onLoaded(loaded) {
      if (loaded.bracket_generated_at) activeTab.value = 'bracket'
      playersCollapsed.value = !!loaded.swiss_generated_at
    },
    onMatchSelected: payload => emit('selectMatch', payload),
    onRosterChanged: updated => emit('rosterChanged', updated),
    onClosed: () => emit('back'),
    onDeleted: () => emit('deleted', props.eventId),
  })

  const roster = computed(() => event.value?.roster ?? [])
  // Swiss Tournament, from its first Throw until Generate Scores
  const playersLocked = computed(() => !!event.value?.players_locked)

  // Tells Removed Players of the same name apart
  const removedScores = (p: RemovedPlayer) =>
    `${p.matches_played} match${p.matches_played === 1 ? '' : 'es'} played, ${p.match_wins} won, ${p.points} points`

  // The bracket cut: how many of the top of the standings go through
  const bracketCut = computed(() => event.value?.bracket_size ?? null)

  // The standings columns in the Event's Ruleset order, after # and Player
  const columns = computed(() => standingsColumns(event.value?.ruleset))

  function openBracketPrompt() {
    bracketRounds.value = 3
    bracketPlayers.value = bracketCut.value
    bracketFinalsRounds.value = event.value?.finals_rounds_per_match ?? null
    showBracketPrompt.value = true
  }

  // Swiss: the round in play; earlier rounds stay reachable (to fix a score) but folded away
  const roundMatches = computed(() =>
    swissRound.value > 0 ? sortedSwissMatches.value.filter(m => m.swiss_round === swissRound.value) : sortedSwissMatches.value,
  )
  const earlierMatches = computed(() =>
    swissRound.value > 0 ? sortedSwissMatches.value.filter(m => m.swiss_round !== swissRound.value) : [],
  )
  const showEarlier = ref(false)

  // This iPad's lane (the one it last scored on), if this event uses it:
  // its matches are listed first, the rest behind "More matches".
  const myLane = ref(rememberedLane())
  const showMoreMatches = ref(false)
  const laneInEvent = computed(() =>
    !!myLane.value && roundMatches.value.some(m => m.arena_id === myLane.value),
  )
  const myLaneMatches = computed(() =>
    laneInEvent.value ? roundMatches.value.filter(m => m.arena_id === myLane.value) : roundMatches.value,
  )
  const otherMatches = computed(() =>
    laneInEvent.value ? roundMatches.value.filter(m => m.arena_id !== myLane.value) : [],
  )
  const matchSections = computed(() => [
    { key: 'mine', matches: myLaneMatches.value },
    ...(showMoreMatches.value && otherMatches.value.length ? [{ key: 'more', matches: otherMatches.value }] : []),
    ...(showEarlier.value && earlierMatches.value.length ? [{ key: 'earlier', matches: earlierMatches.value }] : []),
  ])

  // Tournament board link (lanes, on deck, standings), to open on a TV or share
  const boardCopied = ref(false)
  async function copyBoardLink() {
    const url = boardUrl(props.eventId)
    try {
      await navigator.clipboard.writeText(url)
      boardCopied.value = true
      setTimeout(() => { boardCopied.value = false }, 2000)
    } catch {
      window.prompt('Copy the board link:', url)
    }
  }
  const players = computed(() => listedPlayers(roster.value))
  const nameOf = (id: string | null) => displayPlayer(id, roster.value)

  // The one thrower being edited, and which departure is awaiting confirmation
  const editingId = ref<string | null>(null)
  const editName = ref('')
  const departing = ref<'leave' | 'remove' | null>(null)

  function toggleEdit(player: RosterPlayer) {
    editingId.value = editingId.value === player.player_id ? null : player.player_id
    editName.value = player.name
    departing.value = null
  }

  async function saveName(player: RosterPlayer) {
    const name = editName.value.trim()
    if (!name || name === player.name) return
    if (await renameEventPlayer(player.player_id, name)) editingId.value = null
  }

  async function confirmDeparture(player: RosterPlayer) {
    const action = departing.value === 'remove' ? removeFromEvent : leaveEarly
    editingId.value = null
    departing.value = null
    await action(player.player_id)
  }

  onMounted(load)

  // The Bookings the event came from, for the delete prompt; '' for one made by hand
  const bookingNote = computed(() => {
    const source = bookingSourceLabel(event.value?.source, event.value?.booking_system)
    if (!source) return ''
    const count = event.value?.checkfront_booking_ids?.length ?? 1
    return count > 1
      ? `Its ${count} bookings from ${source} won't be imported again.`
      : `Its booking from ${source} won't be imported again.`
  })

  async function startDelete() {
    deleteStep.value = 'losses'
    await askDelete()
  }

  async function confirmCloseEvent() {
    closing.value = false
    await closeEvent()
  }
</script>

<template>
  <div class="event-detail">
    <div class="modal-header">
      <h2 class="modal-title">
        {{ event?.event_name ?? 'Event' }}
        <ArenaChips :arenaIds="event?.arena_ids" />
        <span v-if="event" class="type-badge" :class="eventType">{{ eventType === 'tournament' ? 'Tournament' : 'Standard' }}</span>
        <span v-if="event && rulesetTag(event.ruleset)" class="type-badge ruleset">{{ rulesetTag(event.ruleset) }}</span>
        <span v-if="event?.booking_cancelled_at" class="type-badge cancelled">Booking cancelled</span>
      </h2>
      <button class="modal-cancel back-btn" @click="emit('back')">Back</button>
    </div>

    <div v-if="loading" class="state-msg">Loading…</div>
    <p v-else-if="error && !event" class="modal-error">{{ error }}</p>
    <template v-else-if="event">
      <div v-if="eventType === 'tournament'" class="board-links">
        <a class="outline-pill-btn board-btn" :href="boardUrl(event.event_id)" target="_blank" rel="noopener">Open Board</a>
        <button class="outline-pill-btn board-btn" @click="copyBoardLink">{{ boardCopied ? 'Copied' : 'Copy Board Link' }}</button>
        <span class="style-hint">Lanes, who is on deck, and standings, for a TV or phones.</span>
      </div>
      <p v-if="event.booking_cancelled_at" class="cancelled-note">
        This Booking was cancelled in Checkfront<span v-if="event.checkfront_booking_code"> ({{ event.checkfront_booking_code }})</span>.
        The event stays open: close it once no one is playing.
      </p>
      <p v-if="!event.arena_ids?.length && !event.is_finished" class="lane-note">Not on a lane yet. Open Lanes to put this group on a color; its matches are then dealt onto that color's lanes.</p>
      <p v-if="error" class="modal-error">{{ error }}</p>

      <!-- Stage tabs once the bracket exists, so users can go back to swiss -->
      <div v-if="bracketGenerated" class="stage-tabs">
        <button class="stage-tab" :class="{ active: activeTab === 'swiss' }" @click="activeTab = 'swiss'">Swiss</button>
        <button class="stage-tab" :class="{ active: activeTab === 'bracket' }" @click="activeTab = 'bracket'">Bracket</button>
      </div>

      <template v-if="!bracketGenerated || activeTab === 'swiss'">
      <!-- Event type: switchable until matches are generated (how a Checkfront
           booking becomes a tournament). Afterwards only the header badge shows it. -->
      <section v-if="canChangeType" class="section">
        <h3 class="section-title">Event Type</h3>
        <div class="style-toggle" role="group" aria-label="Event type">
          <button
            v-for="option in EVENT_TYPE_OPTIONS"
            :key="option.value"
            type="button"
            class="style-btn"
            :class="{ active: eventType === option.value }"
            :aria-pressed="eventType === option.value"
            :disabled="busy"
            @click="changeEventType(option.value)"
          >{{ option.label }}</button>
        </div>
        <p class="style-hint">
          <template v-if="eventType === 'tournament'">Swiss by default. Locks once matches are generated.</template>
          <template v-else>Everyday group. Switch to Tournament for a tournament day; this locks once matches are generated.</template>
        </p>
      </section>

      <!-- Players (collapsed once the swiss stage is generated, but still
           reachable so late arrivals can be marked) -->
      <section class="section">
        <button
          class="section-title section-toggle"
          :aria-expanded="!playersCollapsed"
          @click="playersCollapsed = !playersCollapsed"
        >
          Players
          <span class="toggle-indicator">{{ playersCollapsed ? '▸' : '▾' }}</span>
        </button>
        <template v-if="!playersCollapsed">
        <p v-if="bookingSourceLabel(event.source, event.booking_system)" class="checkfront-players-note">
          Players imported from {{ bookingSourceLabel(event.source, event.booking_system) }}
          <span v-if="event.checkfront_booking_code">({{ event.checkfront_booking_code }})</span>.
          Add names below for extra throwers or walk-ins.
        </p>
        <p v-if="playersLocked" class="lane-note">
          Players are locked from the first Throw of Swiss Round 1 until you press Generate Scores: nobody can be
          added, leave early, be removed or return. If someone goes home, enter their scores for them.
        </p>
        <p v-else-if="event.closed_to_new_players && !event.is_finished" class="lane-note">
          Swiss Round 1 has been played, so new Players can't join. Type a Removed Player's name to bring them back.
        </p>
        <ul class="player-list">
          <li v-for="player in players" :key="player.player_id" class="player-item">
            <div class="player-row">
              <span class="player-name">
                {{ player.name }}
                <span v-if="player.status === 'left'" class="late-badge left-badge">Left</span>
                <span v-else-if="event.late_players.includes(player.player_id)" class="late-badge">Late</span>
              </span>
              <button
                class="outline-pill-btn player-btn"
                :disabled="busy || event.is_finished"
                :aria-expanded="editingId === player.player_id"
                :aria-label="`Edit ${player.name}`"
                @click="toggleEdit(player)"
              >{{ editingId === player.player_id ? 'Done' : 'Edit' }}</button>
            </div>
            <div v-if="editingId === player.player_id && !event.is_finished" class="player-edit">
              <div class="add-player-row">
                <input
                  class="modal-input add-player-input"
                  v-model="editName"
                  aria-label="Player name"
                  maxlength="128"
                  :disabled="busy"
                  @keyup.enter="saveName(player)"
                />
                <button
                  class="modal-submit"
                  :disabled="busy || !editName.trim() || editName.trim() === player.name"
                  @click="saveName(player)"
                >Save Name</button>
              </div>
              <template v-if="departing">
                <p class="style-hint">
                  <template v-if="departing === 'leave'">{{ player.name }} stays in the standings with the scores so far.</template>
                  <template v-else>{{ player.name }} is taken out of the event and the standings. Opponents keep their scores.</template>
                  Pool Play Matches not yet thrown become Ghost Matches for their opponents, and Bracket opponents advance.
                </p>
                <div class="player-actions">
                  <button class="outline-pill-btn player-btn" :disabled="busy" @click="departing = null">Cancel</button>
                  <button class="outline-pill-btn player-btn danger-btn" :disabled="busy || playersLocked" @click="confirmDeparture(player)">
                    {{ departing === 'leave' ? 'Confirm Leave Early' : 'Confirm Remove' }}
                  </button>
                </div>
              </template>
              <div v-else class="player-actions">
                <template v-if="player.status === 'active'">
                  <button class="outline-pill-btn player-btn" :disabled="busy" @click="toggleLate(player.player_id)">
                    {{ event.late_players.includes(player.player_id) ? 'Arrived' : 'Mark Late' }}
                  </button>
                  <button class="outline-pill-btn player-btn" :disabled="busy || playersLocked" @click="departing = 'leave'">Leave Early</button>
                </template>
                <button v-else class="outline-pill-btn player-btn" :disabled="busy || playersLocked" @click="bringBack(player.player_id)">Return</button>
                <button class="outline-pill-btn player-btn danger-btn" :disabled="busy || playersLocked" @click="departing = 'remove'">Remove</button>
              </div>
            </div>
          </li>
        </ul>
        <div class="add-player-row" v-if="!event.is_finished">
          <input
            class="modal-input add-player-input"
            v-model="newPlayer"
            :placeholder="event.closed_to_new_players ? 'Removed player name' : 'New player name'"
            :disabled="busy || playersLocked"
            @keyup.enter="submitAddPlayer()"
          />
          <button class="modal-submit" :disabled="busy || playersLocked || !newPlayer.trim()" @click="submitAddPlayer()">Add</button>
        </div>

        <!-- Adding the name of a Removed Player: bring them back, or someone new? -->
        <div v-if="removedChoice" class="confirm-box removed-choice">
          <p class="confirm-text">
            <strong>{{ removedChoice.name }}</strong> was removed from this event. Bring them back with their scores<template v-if="removedChoice.can_add_new">, or add a new player</template>?
          </p>
          <ul class="player-list">
            <li v-for="player in removedChoice.removed" :key="player.player_id" class="player-item">
              <div class="player-row">
                <span>
                  <span class="player-name">{{ player.name }}</span>
                  <span class="style-hint removed-scores">{{ removedScores(player) }}</span>
                </span>
                <button class="outline-pill-btn player-btn" :disabled="busy || playersLocked" @click="bringBack(player.player_id)">Bring Back</button>
              </div>
            </li>
          </ul>
          <div class="modal-actions">
            <button class="modal-cancel" :disabled="busy" @click="removedChoice = null">Cancel</button>
            <button v-if="removedChoice.can_add_new" class="modal-submit" :disabled="busy" @click="submitAddPlayer(true)">Add a New Player</button>
          </div>
        </div>
        </template>
      </section>

      <!-- Group-stage matches: round robin by default for standard groups, Swiss by default for tournaments -->
      <section class="section">
        <h3 class="section-title">{{ pairingStyle === 'swiss' ? 'Swiss' : 'Round Robin' }}</h3>
        <template v-if="!swissGenerated">
          <div class="style-toggle" role="group" aria-label="Match style">
            <button
              v-for="option in rules.styleOptions"
              :key="option.value"
              type="button"
              class="style-btn"
              :class="{ active: pairingStyle === option.value }"
              :aria-pressed="pairingStyle === option.value"
              @click="pairingStyle = option.value"
            >{{ option.label }}</button>
          </div>
          <p class="style-hint">
            <template v-if="pairingStyle === 'swiss'">Everyone throws once per Swiss Round. Swiss Round 1 is drawn at random; after that, Players with the same record meet (winners against winners). Pair each Swiss Round when the last one is finished.</template>
            <template v-else-if="rules.tournament">Everyone plays everyone once.</template>
            <template v-else>Everyone plays everyone once. The usual everyday style.</template>
          </p>
          <div v-if="pairingStyle === 'swiss'" class="config-row">
            <label class="modal-label">Swiss Rounds</label>
            <input class="modal-input config-input" type="number" min="1" max="20" v-model.number="configMatches" />
          </div>
          <div class="config-row">
            <label class="modal-label">Rounds per match</label>
            <input class="modal-input config-input" type="number" min="1" max="10" v-model.number="configRounds" />
          </div>
          <button class="modal-submit full-btn" :disabled="busy || event.players.length < 2" @click="saveConfigAndGenerate">
            Generate Matches
          </button>
        </template>
        <template v-else>
          <div v-if="needsRegen" class="regen-block">
            <p class="regen-note">
              Roster changed — update the matches to include everyone. Scores already entered are kept;
              new players get matches added.
            </p>
            <button class="modal-submit full-btn" :disabled="busy || event.players.length < 2" @click="regenerateMatches">
              Update Matches
            </button>
            <button class="modal-cancel full-btn" :disabled="busy" @click="needsRegen = false">
              Cancel
            </button>
          </div>
          <p v-if="laneInEvent" class="my-lane">
            Your lane: <strong>{{ laneLabel(myLane) }}</strong>
            <span v-if="!myLaneMatches.length"> · no matches on it</span>
          </p>
          <template v-for="section in matchSections" :key="section.key">
          <h4 v-if="section.key === 'more'" class="more-title">Other lanes</h4>
          <h4 v-else-if="section.key === 'earlier'" class="more-title">Earlier Swiss Rounds</h4>
          <ul class="match-list">
            <li
              v-for="match in section.matches"
              :key="match.match_id"
              class="match-item"
              :class="matchStatus(match)"
              role="button"
              tabindex="0"
              @click="selectMatch(match)"
              @keydown.enter.prevent="selectMatch(match)"
              @keydown.space.prevent="selectMatch(match)"
            >
              <span class="match-name">
                {{ matchLabel(match, roster) }}
                <span v-if="match.arena_id || match.swiss_round" class="match-lane">
                  <template v-if="match.swiss_round">Swiss Round {{ match.swiss_round }}</template>
                  <template v-if="match.swiss_round && match.arena_id"> · </template>
                  <template v-if="match.arena_id">{{ laneLabel(match.arena_id) }}</template>
                </span>
              </span>
              <span class="match-status">
                <template v-if="match.is_finished">{{ match.winner_id ? `Won: ${nameOf(match.winner_id)}` : 'Finished' }}</template>
                <template v-else-if="match.is_locked">In use by {{ holderLabel(match.locked_by) }}</template>
                <template v-else-if="lateMatch(match)">Delayed — late thrower</template>
                <template v-else>Open</template>
              </span>
            </li>
          </ul>
          </template>
          <div v-if="otherMatches.length || earlierMatches.length" class="more-row">
          <button
            v-if="otherMatches.length"
            class="outline-pill-btn more-btn"
            :aria-expanded="showMoreMatches"
            @click="showMoreMatches = !showMoreMatches"
          >{{ showMoreMatches ? 'Fewer matches' : `More matches (${otherMatches.length})` }}</button>
          <button
            v-if="earlierMatches.length"
            class="outline-pill-btn more-btn"
            :aria-expanded="showEarlier"
            @click="showEarlier = !showEarlier"
          >{{ showEarlier ? 'Hide earlier Swiss Rounds' : `Earlier Swiss Rounds (${earlierMatches.length})` }}</button>
          </div>
          <!-- Swiss: the next Swiss Round is paired from results, when Staff ask -->
          <div v-if="swissRound > 0" class="swiss-round">
            <p class="swiss-round-label">
              Swiss Round {{ swissRound }} of {{ swissRounds }}
              <span v-if="roundMatchesLeft"> · {{ roundMatchesLeft }} match{{ roundMatchesLeft === 1 ? '' : 'es' }} left</span>
              <span v-else-if="swissRound >= swissRounds"> · all Swiss Rounds paired</span>
            </p>
          </div>
          <!-- Swiss: one button. Pair the next Swiss Round while Swiss Rounds remain, then the final standings -->
          <button v-if="canPairNextRound" class="modal-submit full-btn" :disabled="busy" @click="pairNextRound">
            Pair Swiss Round {{ swissRound + 1 }}
          </button>
          <button v-else class="modal-submit full-btn" :disabled="busy" @click="generateScores">
            Generate Scores
          </button>
        </template>
      </section>

      <!-- Standings -->
      <section class="section" v-if="standings">
        <h3 class="section-title">Standings</h3>
        <table class="standings-table">
          <thead>
            <tr>
              <th>#</th><th>Player</th>
              <th v-for="column in columns" :key="column.label" :title="column.title">{{ column.label }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="(s, i) in standings"
              :key="s.player"
              :class="{ advances: bracketCut !== null && i < bracketCut, 'cut-line': bracketCut !== null && i === bracketCut - 1 }"
            >
              <td>{{ i + 1 }}</td>
              <td>{{ nameOf(s.player) }}</td>
              <td v-for="column in columns" :key="column.label">{{ column.value(s) }}</td>
            </tr>
          </tbody>
        </table>
        <p v-if="bracketCut !== null" class="cut-note">Top {{ bracketCut }} go on to the bracket.</p>

        <template v-if="!bracketGenerated">
          <button v-if="!showBracketPrompt" class="modal-submit full-btn" :disabled="busy" @click="openBracketPrompt">
            Generate Tournament Bracket
          </button>
          <div v-else class="bracket-prompt">
            <!-- The settings side by side -->
            <div class="bracket-settings">
              <label class="inline-field">
                <span class="modal-label">Players</span>
                <input
                  class="modal-input config-input"
                  type="number"
                  min="2"
                  :max="standings?.length ?? 128"
                  inputmode="numeric"
                  v-model.number="bracketPlayers"
                  placeholder="All"
                />
              </label>
              <label class="inline-field">
                <span class="modal-label">Rounds / match</span>
                <input class="modal-input config-input" type="number" min="1" max="10" v-model.number="bracketRounds" />
              </label>
              <label class="inline-field">
                <span class="modal-label">QF &amp; final rounds</span>
                <input
                  class="modal-input config-input"
                  type="number"
                  min="1"
                  max="10"
                  v-model.number="bracketFinalsRounds"
                  placeholder="Same"
                />
              </label>
            </div>
            <p class="style-hint">The top of the standings, seeded opposite: 1st v last, middle v middle. Byes go to the top seeds when the number isn't 2, 4, 8, 16…</p>
            <div class="modal-actions">
              <button class="modal-cancel" :disabled="busy" @click="showBracketPrompt = false">Cancel</button>
              <button class="modal-submit" :disabled="busy" @click="confirmBracket">Start Bracket</button>
            </div>
          </div>
        </template>
      </section>
      </template>

      <!-- Bracket -->
      <section class="section" v-if="bracketGenerated && activeTab === 'bracket'">
        <h3 class="section-title">Tournament Bracket</h3>
        <BracketView :matches="bracketMatches" :roster="roster" :myLane="myLane" :clientId="clientId" @select="selectMatch" @updateRounds="changeMatchRounds" />
      </section>

      <button
        v-if="!event.is_finished"
        class="modal-cancel close-event-btn"
        :disabled="busy"
        @click="closing = true"
      >Close Event</button>

      <!-- Set apart from Close Event, so neither is tapped for the other -->
      <div class="delete-event">
        <button class="outline-pill-btn danger-btn" :disabled="busy" @click="startDelete">Delete Event</button>
      </div>
    </template>

    <!-- Delete event: two popups, closed only by ✕ or Cancel -->
    <Teleport to="body">
      <div v-if="deleting" class="modal-overlay">
        <div class="modal delete-modal" role="dialog" aria-modal="true" aria-labelledby="delete-event-title">
          <button type="button" class="modal-close" aria-label="Close" @click="deleting = null">✕</button>
          <template v-if="deleteStep === 'losses'">
            <h2 id="delete-event-title" class="modal-title">Delete this event?</h2>
            <p class="confirm-text">
              <template v-if="deleting.scoredMatches">
                <strong>{{ deleting.scoredMatches }} match{{ deleting.scoredMatches === 1 ? '' : 'es' }} with scores</strong>
                in <strong>{{ event?.event_name }}</strong> will be lost for good.
              </template>
              <template v-else>No match in <strong>{{ event?.event_name }}</strong> has scores.</template>
            </p>
            <p v-if="deleting.openElsewhere" class="regen-note delete-warning">
              {{ deleting.openElsewhere === 1 ? 'A match is' : `${deleting.openElsewhere} matches are` }} open on another Client. Its scores can't be saved once the event is deleted.
            </p>
            <p v-if="bookingNote" class="confirm-text">{{ bookingNote }} You can still create an event for it by hand.</p>
            <div class="modal-actions">
              <button class="modal-cancel" @click="deleting = null">Cancel</button>
              <button class="modal-submit danger" @click="deleteStep = 'final'">Continue</button>
            </div>
          </template>
          <template v-else>
            <h2 id="delete-event-title" class="modal-title">Are you sure?</h2>
            <p class="confirm-text"><strong>{{ event?.event_name }}</strong> will be deleted for good. This can't be undone.</p>
            <div class="modal-actions">
              <button class="modal-cancel" @click="deleting = null">Cancel</button>
              <button class="modal-submit danger" @click="confirmDelete">Delete for Good</button>
            </div>
          </template>
        </div>
      </div>
    </Teleport>

    <!-- Close event confirmation -->
    <div v-if="closing" class="confirm-box">
      <p class="confirm-text">
        Close <strong>{{ event?.event_name }}</strong>? Scores can no longer be changed and the event is hidden from the list.
      </p>
      <div class="modal-actions">
        <button class="modal-cancel" @click="closing = false">Cancel</button>
        <button class="modal-submit danger" @click="confirmCloseEvent">Close Event</button>
      </div>
    </div>

    <!-- Lock takeover notice -->
    <div v-if="takeover" class="confirm-box">
      <p class="confirm-text">
        This match is already being scored on <strong>{{ holderLabel(takeover.lockedBy) }}</strong>.
      </p>
      <div class="modal-actions">
        <button class="modal-cancel" @click="takeover = null">Cancel</button>
        <button class="modal-submit danger" @click="confirmTakeover">Override &amp; Take Over</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.event-detail {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.back-btn {
  padding: 6px 14px;
  font-size: 0.8rem;
}

.state-msg {
  color: #475569;
  font-size: 0.95rem;
  padding: 12px 0;
}

.stage-tabs {
  display: flex;
  border-bottom: 2px solid var(--color-bg-secondary);
}

.stage-tab {
  flex: 1;
  padding: 10px;
  background: none;
  border: none;
  border-bottom: 2px solid transparent;
  margin-bottom: -2px;
  color: #64748b;
  font-size: 0.85rem;
  font-weight: bold;
  text-transform: uppercase;
  letter-spacing: 1px;
  cursor: pointer;
}

.stage-tab.active {
  color: var(--color-purple);
  border-bottom-color: var(--color-purple);
}

.section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.checkfront-players-note {
  margin: 0;
  font-size: 0.8rem;
  color: var(--color-muted);
  line-height: 1.4;
}

.match-lane {
  display: block;
  margin-top: 2px;
  font-size: 0.72rem;
  font-weight: bold;
  color: #fbbf24;
}

.section-title {
  margin: 0;
  font-size: 0.85rem;
  font-weight: bold;
  text-transform: uppercase;
  letter-spacing: 1px;
  color: var(--color-purple);
  border-bottom: 1px solid var(--color-bg-secondary);
  padding-bottom: 4px;
}

.section-toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  background: none;
  border: none;
  border-bottom: 1px solid var(--color-bg-secondary);
  padding: 0 0 4px;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}

.toggle-indicator {
  font-size: 0.8rem;
  color: var(--color-muted);
}

.player-list, .match-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.player-item, .match-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  background: var(--color-bg-input);
  border: 1px solid var(--color-bg-secondary);
  border-radius: var(--radius-md);
}

.match-item {
  cursor: pointer;
}

.match-item[role="button"]:focus-visible {
  outline: 2px solid var(--color-purple-focus);
  outline-offset: 2px;
}

.match-item:hover {
  border-color: var(--color-purple);
}

/* Finished: green */
.match-item.finished {
  border-color: #059669;
  background: #022c22;
}

.match-item.finished .match-status { color: #34d399; }

.match-item.locked .match-status {
  color: #fbbf24;
}

.player-name, .match-name {
  font-weight: bold;
  color: var(--color-text);
}

.match-status {
  font-size: 0.75rem;
  color: #94a3b8;
}

.late-badge {
  margin-left: 8px;
  padding: 2px 8px;
  font-size: 0.7rem;
  font-weight: bold;
  text-transform: uppercase;
  background: #3b2800;
  color: #fbbf24;
  border-radius: 10px;
}

.player-item {
  flex-direction: column;
  align-items: stretch;
  gap: 8px;
}

.player-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.player-edit {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.player-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.player-btn {
  font-size: 0.8rem;
  padding: 8px 14px;
}

.left-badge {
  background: var(--color-bg-secondary);
  color: var(--color-muted);
}

.danger-btn {
  color: #f87171;
  border-color: #f87171;
}

.add-player-row {
  display: flex;
  gap: 8px;
}

.add-player-input { flex: 1; }

.style-hint {
  margin: 0;
  font-size: 0.8rem;
  color: var(--color-muted);
  line-height: 1.4;
}

.config-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.config-row .modal-label { margin: 0; }

.config-input {
  width: 80px;
  text-align: center;
}

.full-btn {
  width: 100%;
}

.regen-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.regen-note {
  margin: 0;
  padding: 8px 12px;
  font-size: 0.8rem;
  color: #fbbf24;
  background: #3b2800;
  border-radius: var(--radius-md);
}

.standings-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.85rem;
}

.standings-table th {
  text-align: left;
  padding: 6px 8px;
  color: var(--color-purple);
  text-transform: uppercase;
  font-size: 0.7rem;
  letter-spacing: 1px;
  border-bottom: 2px solid var(--color-purple);
}

.standings-table td {
  padding: 6px 8px;
  color: var(--color-text);
  border-bottom: 1px solid var(--color-bg-secondary);
}

.standings-table tr:first-child td {
  color: #34d399;
  font-weight: bold;
}

.standings-table tr.advances td:first-child { box-shadow: inset 3px 0 0 #34d399; }
.standings-table tr.cut-line td { border-bottom: 2px dashed #34d399; }

.cut-note {
  margin: 0;
  font-size: 0.8rem;
  color: #34d399;
}

.bracket-settings {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}

.inline-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.inline-field .modal-label { margin: 0; }

.bracket-prompt {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.confirm-box {
  position: sticky;
  bottom: 0;
  background: var(--color-bg-input);
  border: 1px solid #eab308;
  border-radius: var(--radius-md);
  padding: 12px 16px;
}

.removed-scores { display: block; }

.confirm-text {
  margin: 0 0 8px;
  color: var(--color-text);
  font-size: 0.9rem;
}

.modal-submit.danger {
  background: #b45309;
}

.close-event-btn {
  align-self: flex-end;
  font-size: 0.8rem;
  padding: 6px 14px;
}

.delete-event {
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid var(--color-bg-secondary);
}

.delete-modal { max-width: 440px; }

.delete-warning { margin-bottom: 8px; }

.my-lane {
  margin: 0;
  font-size: 0.85rem;
  color: var(--color-muted);
}

.my-lane strong { color: #60a5fa; }

.more-title {
  margin: 6px 0 0;
  font-size: 0.75rem;
  font-weight: bold;
  text-transform: uppercase;
  letter-spacing: 1px;
  color: var(--color-muted);
}

.more-row {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
}

.more-btn {
  align-self: center;
  min-height: var(--touch-min);
  padding: 0 18px;
  font-size: 0.85rem;
}

.swiss-round {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.swiss-round-label {
  margin: 0;
  font-size: 0.85rem;
  font-weight: bold;
  color: #a78bfa;
}

.board-links {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.board-btn {
  font-size: 0.8rem;
  padding: 8px 14px;
  text-decoration: none;
}

.cancelled-note {
  margin: 0;
  font-size: 0.8rem;
  font-weight: bold;
  color: #f87171;
}

.lane-note {
  margin: 0;
  font-size: 0.8rem;
  color: #fbbf24;
}

.modal-title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
</style>
