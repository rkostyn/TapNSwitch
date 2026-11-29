<script setup lang="ts">
  import { ref, computed, onMounted, nextTick } from 'vue'
  import { getEvents, createEvent, apiErrorMessage, type ApiEvent, type EventType } from '../api'
  import { EVENT_TYPE_OPTIONS, eventTypeOf } from '../eventType'
  import type { SelectMatchPayload } from '../match'
  import EventDetail from './EventDetail.vue'
  import ArenaChips from './ArenaChips.vue'

  const props = defineProps<{ initialEventId?: string | null }>()
  const emit = defineEmits<{
    close: []
    selectMatch: [payload: SelectMatchPayload]
    rosterChanged: [event: ApiEvent]
  }>()

  const view = ref<'list' | 'create' | 'detail'>(props.initialEventId ? 'detail' : 'list')
  const selectedEventId = ref<string | null>(props.initialEventId ?? null)

  function openEvent(event: ApiEvent) {
    selectedEventId.value = event.event_id
    view.value = 'detail'
  }

  function onSelectMatch(payload: SelectMatchPayload) {
    emit('selectMatch', payload)
    emit('close')
  }

  // list state
  const events = ref<ApiEvent[]>([])
  const listLoading = ref(true)
  const listError = ref('')
  const showClosed = ref(false)
  const eventSearch = ref('')
  let searchTimer: ReturnType<typeof setTimeout> | null = null

  const todayLabel = new Date().toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' })

  const visibleEvents = computed(() =>
    showClosed.value ? events.value : events.value.filter(e => !e.is_finished)
  )
  const closedCount = computed(() => events.value.filter(e => e.is_finished).length)

  async function loadEvents() {
    listLoading.value = true
    listError.value = ''
    try {
      const q = eventSearch.value.trim()
      events.value = await getEvents(q ? { q } : undefined)
    } catch (e) {
      console.error('Failed to load the events list', e)
      listError.value = 'Failed to load events.'
    } finally {
      listLoading.value = false
    }
  }

  function onSearchInput() {
    if (searchTimer) clearTimeout(searchTimer)
    searchTimer = setTimeout(loadEvents, 300)
  }

  onMounted(loadEvents)

  // create state
  const eventName = ref('')
  const eventType = ref<EventType>('standard')
  // Tournaments: how many of the top of the swiss standings go to the bracket (blank: everyone)
  const bracketSize = ref<number | null>(null)
  const players = ref(['', ''])
  const createLoading = ref(false)
  const createError = ref('')

  function focusPlayer(index: number) {
    nextTick(() => document.getElementById(`new-event-player-${index}`)?.focus())
  }

  function addPlayer() {
    players.value.push('')
    focusPlayer(players.value.length - 1)
  }

  // Tab out of the last, filled-in player box adds the next box and moves to it
  function onPlayerTab(index: number, event: KeyboardEvent) {
    if (event.shiftKey || index !== players.value.length - 1 || !players.value[index]?.trim()) return
    event.preventDefault()
    addPlayer()
  }

  function removePlayer(index: number) {
    players.value.splice(index, 1)
  }

  function openCreate() {
    eventName.value = ''
    eventType.value = 'standard'
    bracketSize.value = null
    players.value = ['', '']
    createError.value = ''
    view.value = 'create'
  }

  async function submitCreate() {
    createError.value = ''
    const name = eventName.value.trim()
    const playerList = players.value.map(p => p.trim()).filter(Boolean)

    if (!name) { createError.value = 'Event name is required.'; return }
    if (playerList.length < 2) { createError.value = 'At least 2 players are required.'; return }
    const cut = eventType.value === 'tournament' && bracketSize.value ? Math.round(bracketSize.value) : null
    if (cut !== null && (cut < 2 || cut > 128)) { createError.value = 'Players advancing to the bracket must be between 2 and 128.'; return }

    createLoading.value = true
    try {
      await createEvent(name, playerList, eventType.value, cut)
      await loadEvents()
      view.value = 'list'
    } catch (e) {
      console.error('Failed to create event', e)
      createError.value = apiErrorMessage(e, 'Failed to create event.')
    } finally {
      createLoading.value = false
    }
  }
</script>

<template>
  <Teleport to="body">
    <div class="modal-overlay" @click.self="emit('close')">
      <div class="modal" :class="{ wide: view === 'detail' }">

        <!-- Event detail view -->
        <EventDetail
          v-if="view === 'detail' && selectedEventId"
          :eventId="selectedEventId"
          @back="view = 'list'; loadEvents()"
          @selectMatch="onSelectMatch"
          @rosterChanged="emit('rosterChanged', $event)"
        />

        <!-- List view -->
        <template v-else-if="view === 'list'">
          <div class="modal-header">
            <div>
              <h2 class="modal-title">Events</h2>
              <p class="list-subtitle">Today · {{ todayLabel }}</p>
            </div>
            <button class="modal-submit new-event-btn" @click="openCreate">+ New Event</button>
          </div>

          <input
            class="modal-input event-search-input"
            v-model="eventSearch"
            type="search"
            placeholder="Search booking, event, or player…"
            :disabled="listLoading"
            @input="onSearchInput"
          />

          <div v-if="listLoading" class="state-msg">Loading…</div>
          <div v-else-if="listError" class="modal-error">{{ listError }}</div>
          <template v-else>
            <div v-if="visibleEvents.length === 0" class="state-msg">
              {{ eventSearch ? 'No matches today.' : (events.length === 0 ? 'No events today.' : 'No open events today.') }}
            </div>
            <ul v-else class="event-list">
              <li
                v-for="event in visibleEvents"
                :key="event.event_id"
                class="event-item"
                role="button"
                tabindex="0"
                @click="openEvent(event)"
                @keydown.enter.prevent="openEvent(event)"
                @keydown.space.prevent="openEvent(event)"
              >
                <span class="event-name">
                  {{ event.event_name }}
                  <ArenaChips :arenaIds="event.arena_ids" />
                  <span v-if="eventTypeOf(event) === 'tournament'" class="type-badge tournament">Tournament</span>
                  <span v-if="event.source === 'checkfront'" class="checkfront-badge">Checkfront</span>
                  <span v-if="event.is_finished" class="closed-badge">Closed</span>
                </span>
                <span class="event-meta">
                  <span v-if="event.checkfront_booking_code" class="event-code">{{ event.checkfront_booking_code }}</span>
                  <span class="event-players">{{ event.players?.length ?? 0 }} players</span>
                </span>
              </li>
            </ul>
            <button v-if="closedCount > 0" class="outline-pill-btn show-closed-btn" @click="showClosed = !showClosed">
              {{ showClosed ? 'Hide closed events' : `Show ${closedCount} closed event${closedCount === 1 ? '' : 's'}` }}
            </button>
          </template>

          <div class="modal-actions">
            <button class="modal-cancel" @click="emit('close')">Close</button>
          </div>
        </template>

        <!-- Create view -->
        <template v-else>
          <div class="modal-header">
            <h2 class="modal-title">New Event</h2>
          </div>

          <label class="modal-label">Event Name</label>
          <input
            class="modal-input"
            v-model="eventName"
            placeholder="Event name"
            :disabled="createLoading"
          />

          <span id="new-event-type-label" class="modal-label">Event Type</span>
          <div class="style-toggle" role="group" aria-labelledby="new-event-type-label">
            <button
              v-for="option in EVENT_TYPE_OPTIONS"
              :key="option.value"
              type="button"
              class="style-btn"
              :class="{ active: eventType === option.value }"
              :aria-pressed="eventType === option.value"
              :disabled="createLoading"
              @click="eventType = option.value"
            >{{ option.label }}</button>
          </div>
          <p class="type-hint">
            <template v-if="eventType === 'tournament'">Swiss by default.</template>
            <template v-else>Everyday group, round robin by default.</template>
          </p>

          <template v-if="eventType === 'tournament'">
            <label class="modal-label" for="new-event-bracket-size">Players advancing to bracket</label>
            <input
              id="new-event-bracket-size"
              class="modal-input"
              type="number"
              min="2"
              max="128"
              inputmode="numeric"
              v-model.number="bracketSize"
              placeholder="Everyone"
              :disabled="createLoading"
            />
            <p class="type-hint">The top of the Swiss standings go on to the bracket, seeded opposite: 1st v last, middle v middle. You can change it when the bracket starts.</p>
          </template>

          <label class="modal-label">Players</label>
          <div class="player-list">
            <div v-for="(_, i) in players" :key="i" class="player-row">
              <input
                :id="`new-event-player-${i}`"
                class="modal-input player-input"
                v-model="players[i]"
                @keydown.tab="onPlayerTab(i, $event)"
                :placeholder="`Player ${i + 1}`"
                :disabled="createLoading"
              />
              <button
                v-if="players.length > 2"
                class="remove-btn"
                @click="removePlayer(i)"
                :disabled="createLoading"
              >✕</button>
            </div>
          </div>

          <button class="outline-pill-btn add-player-btn" @click="addPlayer" :disabled="createLoading">+ Add Player</button>

          <p v-if="createError" class="modal-error">{{ createError }}</p>

          <div class="modal-actions">
            <button class="modal-cancel" @click="view = 'list'" :disabled="createLoading">Back</button>
            <button class="modal-submit" @click="submitCreate" :disabled="createLoading">
              {{ createLoading ? 'Creating…' : 'Create Event' }}
            </button>
          </div>
        </template>

      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.modal {
  width: min(420px, 94vw);
  max-height: 85vh;
  overflow-y: auto;
}

.modal.wide {
  width: min(860px, 94vw);
}

.event-item[role="button"]:focus-visible {
  outline: 2px solid var(--color-purple-focus);
  outline-offset: 2px;
}

.event-item {
  cursor: pointer;
}

.event-item:hover {
  border-color: var(--color-purple);
}

.new-event-btn {
  padding: 6px 14px;
  font-size: 0.8rem;
}

.list-subtitle {
  margin: 4px 0 0;
  font-size: 0.8rem;
  color: var(--color-muted);
}

.event-search-input {
  margin-bottom: 4px;
}

.closed-badge {
  margin-left: 8px;
  padding: 2px 8px;
  font-size: 0.7rem;
  font-weight: bold;
  text-transform: uppercase;
  background: var(--color-bg-secondary);
  color: var(--color-muted);
  border-radius: 10px;
}

.checkfront-badge {
  margin-left: 8px;
  padding: 2px 8px;
  font-size: 0.7rem;
  font-weight: bold;
  text-transform: uppercase;
  background: #1e293b;
  color: #93c5fd;
  border-radius: 10px;
}

.event-meta {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
}

.event-code {
  font-size: 0.72rem;
  color: #64748b;
}

.show-closed-btn {
  align-self: flex-start;
  font-size: 0.75rem;
  padding: 4px 12px;
}

.type-hint {
  margin: 0;
  font-size: 0.8rem;
  color: var(--color-muted);
  line-height: 1.4;
}

.add-player-btn {
  margin-top: 2px;
}

.state-msg {
  color: #475569;
  font-size: 0.95rem;
  padding: 12px 0;
}

.event-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.event-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 14px;
  background: var(--color-bg-input);
  border: 1px solid var(--color-bg-secondary);
  border-radius: var(--radius-md);
}

.event-name {
  font-weight: bold;
  color: var(--color-text);
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.event-players {
  font-size: 0.8rem;
  color: #475569;
}

.player-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.player-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.player-input { flex: 1; }

.remove-btn {
  flex-shrink: 0;
  width: 28px;
  height: 28px;
  font-size: 0.75rem;
  background: var(--color-border-input);
  color: var(--color-muted);
  border: none;
  border-radius: 50%;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 0;
}

.remove-btn:hover:not(:disabled) { background: #475569; }
</style>
