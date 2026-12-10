<script setup lang="ts">
  import { ref, computed, onMounted } from 'vue'
  import { getFloor, getLaneBoard, assignEventArenas, apiErrorMessage, type ArenaCard, type LaneBoard, type LaneGroup } from '../api'
  import { tvUrl } from '../displayRoute'
  import { arenaLabel } from '../venue'
  import { eventTypeOf } from '../eventType'

  const emit = defineEmits<{
    close: []
    openEvent: [eventId: string]
  }>()

  const board = ref<LaneBoard | null>(null)
  const loading = ref(true)
  const busy = ref(false)
  const error = ref('')
  const selectedId = ref('')

  const waiting = computed(() => board.value?.waiting ?? [])

  // Waiting list: searchable; it scrolls past five groups
  const search = ref('')
  function matchesSearch(group: LaneGroup) {
    const q = search.value.trim().toLowerCase()
    if (!q) return true
    return [group.event_name ?? '', group.checkfront_booking_code ?? '', ...group.players]
      .some(text => text.toLowerCase().includes(q))
  }
  const arenas = computed(() => board.value?.arenas ?? [])
  const laneCount = computed(() => arenas.value.reduce((sum, arena) => sum + arena.lanes.length, 0))
  const needsMore = computed(() => {
    const seen = new Set<string>()
    const extra: LaneGroup[] = []
    for (const arena of arenas.value) {
      const group = arena.group
      if (!group || seen.has(group.event_id)) continue
      seen.add(group.event_id)
      if ((group.arena_ids?.length ?? 0) < (group.suggested_arena_count ?? 1)) extra.push(group)
    }
    return extra
  })
  // Waiting groups first, then groups that need another color. The selected
  // group stays listed after it gets a color, until another one is picked.
  const waitingRows = computed(() => {
    const rows = [
      ...waiting.value.map(group => ({ group, more: false })),
      ...needsMore.value.map(group => ({ group, more: true })),
    ]
    const pinned = selected.value
    if (pinned && !rows.some(row => row.group.event_id === pinned.event_id)) {
      rows.unshift({ group: pinned, more: (pinned.arena_ids?.length ?? 0) > 0 })
    }
    return rows.filter(row => matchesSearch(row.group))
  })

  // Tapping a color that a group is on asks what to do, instead of taking it off
  const arenaMenu = ref<ArenaCard | null>(null)

  async function removeFromArena(arena: ArenaCard) {
    const group = arena.group
    if (!group || !window.confirm(`Take ${groupTitle(group)} off ${arena.name}?`)) return
    arenaMenu.value = null
    busy.value = true
    error.value = ''
    try {
      await assignEventArenas(group.event_id, (group.arena_ids ?? []).filter(id => id !== arena.arena_id))
      await load()
    } catch (e) {
      console.error(`Failed to take event ${group.event_id} off arena ${arena.arena_id}`, e)
      error.value = apiErrorMessage(e, 'Could not take the group off that color.')
    } finally {
      busy.value = false
    }
  }

  // Each lane's TV link, from the account's floor
  const laneUuids = ref<Record<string, string>>({})
  async function loadLaneLinks() {
    try {
      const floor = await getFloor()
      laneUuids.value = Object.fromEntries(floor.arenas.flatMap(a => a.lanes.map(l => [l.lane_id, l.lane_uuid])))
    } catch (e) {
      console.warn('Could not load the lane TV links', e)
    }
  }

  const selected = computed(() => {
    if (!selectedId.value || !board.value) return null
    return (
      waiting.value.find(group => group.event_id === selectedId.value)
      ?? arenas.value.find(arena => arena.group?.event_id === selectedId.value)?.group
      ?? null
    )
  })

  function groupTitle(group: LaneGroup) {
    return group.event_name || 'Untitled group'
  }

  function needsLabel(group: LaneGroup) {
    const have = group.arena_ids?.length ?? 0
    const need = group.suggested_arena_count ?? 1
    if (have >= need) return `${have} arena${have === 1 ? '' : 's'}`
    return `Suggestion: needs ${need} arena${need === 1 ? '' : 's'}${have ? `, has ${have}` : ''}`
  }

  function sessionTime(group: LaneGroup) {
    if (!group.start_timestamp) return ''
    const date = new Date(group.start_timestamp)
    if (Number.isNaN(date.getTime())) return ''
    return date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
  }

  function isSuggested(arena: ArenaCard, group: LaneGroup | null) {
    return !!group?.suggested_arena_ids?.includes(arena.arena_id)
  }

  async function load() {
    loading.value = true
    error.value = ''
    try {
      board.value = await getLaneBoard()
      if (selectedId.value) {
        const stillAround = [
          ...waiting.value,
          ...arenas.value.map(arena => arena.group).filter((group): group is LaneGroup => !!group),
        ].some(group => group.event_id === selectedId.value)
        if (!stillAround) selectedId.value = ''
      }
    } catch (e) {
      console.error('Failed to load the lane board', e)
      error.value = 'Failed to load lanes.'
    } finally {
      loading.value = false
    }
  }

  onMounted(() => {
    void load()
    void loadLaneLinks()
  })

  function selectGroup(group: LaneGroup) {
    selectedId.value = selectedId.value === group.event_id ? '' : group.event_id
    error.value = ''
  }

  async function tapArena(arena: ArenaCard) {
    const occupant = arena.group
    if (occupant && selectedId.value && selectedId.value !== occupant.event_id) {
      error.value = `${arena.name} is already used by ${occupant.event_name}. Clear it first.`
      return
    }
    if (occupant) {
      arenaMenu.value = arena
      return
    }

    // A free color: put the selected group on it as well; with no group
    // selected, show the color (nothing scheduled, and its lane TVs)
    const group = selected.value
    if (!group) {
      error.value = ''
      arenaMenu.value = arena
      return
    }
    const nextIds = [...(group.arena_ids ?? []), arena.arena_id]

    busy.value = true
    error.value = ''
    try {
      await assignEventArenas(group.event_id, nextIds)
      await load()
    } catch (e) {
      console.error(`Failed to assign arena ${arena.arena_id} to event ${group.event_id}`, e)
      error.value = apiErrorMessage(e, 'Could not assign that arena.')
    } finally {
      busy.value = false
    }
  }

  function openGroup(group: LaneGroup) {
    emit('openEvent', group.event_id)
  }
</script>

<template>
  <Teleport to="body">
    <div class="modal-overlay">
      <div class="modal lanes-modal">
        <button type="button" class="modal-close" aria-label="Close" @click="emit('close')">✕</button>
        <div class="modal-header">
          <div>
            <h2 class="modal-title">Lanes</h2>
            <p class="venue-line">{{ board?.venue ?? 'Venue' }} · {{ arenas.length }} arena{{ arenas.length === 1 ? '' : 's' }} · {{ laneCount }} lane{{ laneCount === 1 ? '' : 's' }}</p>
          </div>
          <button class="modal-cancel back-btn" @click="emit('close')">Close</button>
        </div>

        <p class="help">
          Each color is an arena, and each of its lanes can have a match going at once.
          Sync Checkfront, pick a group, then tap a color to send them there.
        </p>

        <p v-if="error" class="modal-error">{{ error }}</p>
        <div v-if="loading" class="state-msg">Loading…</div>

        <div v-else class="lanes-layout">
          <section class="waiting-col">
            <h3 class="section-title">Waiting</h3>
            <p v-if="!search && !waitingRows.length" class="state-msg">Every group has a color.</p>
            <input
              v-model="search"
              class="modal-input waiting-search"
              type="search"
              placeholder="Search groups…"
              aria-label="Search waiting groups"
            />
            <ul class="waiting-list">
              <li
                v-for="row in waitingRows"
                :key="`${row.more ? 'more' : 'wait'}-${row.group.event_id}`"
                class="waiting-item"
                :class="{ selected: selectedId === row.group.event_id }"
                @click="selectGroup(row.group)"
              >
                <span class="waiting-name">
                  {{ groupTitle(row.group) }}
                  <span v-if="eventTypeOf(row.group) === 'tournament'" class="type-badge tournament">Tournament</span>
                  <span v-if="row.group.booking_cancelled_at" class="type-badge cancelled">Booking cancelled</span>
                </span>
                <span v-if="row.more" class="waiting-meta">Already on {{ arenaLabel(row.group.arena_ids) }}</span>
                <span v-else class="waiting-meta">
                  {{ row.group.players.length }} players
                  <span v-if="row.group.checkfront_booking_code"> · {{ row.group.checkfront_booking_code }}</span>
                  <span v-if="sessionTime(row.group)"> · {{ sessionTime(row.group) }}</span>
                </span>
                <span class="waiting-need">{{ needsLabel(row.group) }}</span>
              </li>
            </ul>
            <p v-if="search && !waitingRows.length" class="state-msg">No groups match.</p>
            <p v-if="selected" class="selected-hint">
              {{ groupTitle(selected) }} selected — tap a color to assign.
              <button class="text-btn" @click="openGroup(selected)">Open group</button>
            </p>
          </section>

          <section class="floor">
            <div
              v-for="arena in arenas"
              :key="arena.arena_id"
              class="arena-card"
              role="button"
              :tabindex="busy ? -1 : 0"
              :aria-disabled="busy"
              :class="{
                open: !arena.group,
                occupied: !!arena.group,
                selected: selectedId && arena.group?.event_id === selectedId,
                suggested: isSuggested(arena, selected),
                black: arena.arena_id === 'black',
              }"
              :style="{ '--arena': arena.color, '--arena-text': arena.text_color }"
              @click="!busy && tapArena(arena)"
              @keydown.enter.prevent="!busy && tapArena(arena)"
              @keydown.space.prevent="!busy && tapArena(arena)"
            >
              <span class="arena-name">{{ arena.name }}</span>
              <span class="lane-row">
                <span v-for="lane in arena.lanes" :key="lane.lane_id" class="lane-pill">{{ lane.label }}</span>
              </span>
              <!-- The group on this color, as its own card -->
              <span v-if="arena.group" class="group-card">
                <span class="arena-group">
                  {{ groupTitle(arena.group) }}
                  <span v-if="eventTypeOf(arena.group) === 'tournament'" class="type-badge tournament">Tournament</span>
                  <span v-if="arena.group.booking_cancelled_at" class="type-badge cancelled">Booking cancelled</span>
                </span>
                <span class="arena-group-meta">{{ arena.group.players.length }} players</span>
                <button class="text-btn group-link" type="button" @click.stop="openGroup(arena.group)">Open event →</button>
              </span>
              <span v-else class="arena-open">Open</span>
              <span v-if="isSuggested(arena, selected) && !arena.group" class="suggest-tag">Checkfront hint</span>
              <span v-else-if="arena.group && (arena.group.arena_ids?.length ?? 0) < (arena.group.suggested_arena_count ?? 1)" class="suggest-tag">
                {{ needsLabel(arena.group) }}
              </span>
            </div>
          </section>
        </div>
      </div>
    </div>

    <!-- A color with a group on it: what to do -->
    <div v-if="arenaMenu" class="modal-overlay arena-menu-overlay">
      <div class="modal arena-menu" role="dialog" aria-labelledby="arena-menu-title">
        <button type="button" class="modal-close" aria-label="Close" @click="arenaMenu = null">✕</button>
        <h3 id="arena-menu-title" class="modal-title">{{ arenaMenu.name }}</h3>
        <template v-if="arenaMenu.group">
          <p class="arena-menu-group">{{ groupTitle(arenaMenu.group) }} · {{ arenaMenu.group.players.length }} players</p>
          <button class="modal-submit" :disabled="busy" @click="openGroup(arenaMenu.group!); arenaMenu = null">Open Event</button>
        </template>
        <p v-else class="arena-menu-group">No events scheduled</p>
        <div class="arena-menu-lanes">
          <span class="arena-menu-label">Lanes</span>
          <a
            v-for="lane in arenaMenu.lanes"
            :key="lane.lane_id"
            class="outline-pill-btn lane-link"
            :href="laneUuids[lane.lane_id] ? tvUrl(laneUuids[lane.lane_id]!) : undefined"
            :aria-disabled="!laneUuids[lane.lane_id]"
            target="_blank"
            rel="noopener"
          >{{ lane.label }} TV</a>
        </div>
        <button
          v-if="arenaMenu.group"
          class="modal-cancel remove-btn"
          :disabled="busy"
          @click="removeFromArena(arenaMenu)"
        >Remove from {{ arenaMenu.name }}</button>
        <button class="modal-cancel" :disabled="busy" @click="arenaMenu = null">Cancel</button>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.waiting-search { margin-bottom: 8px; }

.arena-menu-overlay { z-index: 1100; }

.arena-menu {
  width: min(340px, 92vw);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.arena-menu .outline-pill-btn {
  min-height: var(--touch-min);
  font-size: 0.9rem;
}

.arena-menu-group {
  margin: 0;
  font-size: 0.9rem;
  color: var(--color-muted);
}

.arena-menu-lanes { display: flex; flex-direction: column; gap: 6px; }
.arena-menu-label { font-size: 0.75rem; font-weight: bold; text-transform: uppercase; letter-spacing: 1px; color: var(--color-muted); }

/* The same size as Open Event and Cancel */
.lane-link {
  box-sizing: border-box;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  min-height: var(--touch-min);
  padding: 10px 18px;
  font-size: 0.95rem;
  font-weight: bold;
  border-radius: var(--radius-sm);
  text-decoration: none;
}

.arena-menu .remove-btn { color: #f87171; }

.lane-link[aria-disabled="true"] { opacity: 0.5; pointer-events: none; }

.lanes-modal {
  width: min(980px, 96vw);
  max-height: 90vh;
  overflow-y: auto;
}

.venue-line,
.help,
.selected-hint,
.waiting-meta,
.waiting-need,
.arena-group-meta,
.arena-open,
.suggest-tag {
  color: var(--color-muted);
}

.venue-line {
  margin: 4px 0 0;
  font-size: 0.8rem;
}

.help {
  margin: 0;
  font-size: 0.9rem;
  line-height: 1.4;
}

.back-btn {
  padding: 6px 14px;
  font-size: 0.8rem;
}

.state-msg {
  color: #475569;
  font-size: 0.95rem;
  padding: 8px 0;
}

.lanes-layout {
  display: grid;
  grid-template-columns: minmax(220px, 280px) 1fr;
  gap: 20px;
  /* The waiting list's length doesn't stretch the arena cards */
  align-items: start;
}

.section-title {
  margin: 0 0 8px;
  font-size: 0.85rem;
  font-weight: bold;
  text-transform: uppercase;
  letter-spacing: 1px;
  color: var(--color-purple);
}

.waiting-list {
  /* About five groups, then it scrolls */
  max-height: 380px;
  overflow-y: auto;
  overscroll-behavior: contain;
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.waiting-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 10px 12px;
  background: var(--color-bg-input);
  border: 1px solid var(--color-bg-secondary);
  border-radius: var(--radius-md);
  cursor: pointer;
}

.waiting-item.selected,
.arena-card.selected {
  border-color: var(--color-purple);
  box-shadow: 0 0 0 1px var(--color-purple);
}

.waiting-name,
.arena-group {
  font-weight: bold;
  color: var(--color-text);
}

.group-card {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 100%;
  padding: 8px 10px;
  background: #1e2230;
  border: 1px solid var(--arena);
  border-radius: var(--radius-md);
}

.group-card .arena-group {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.group-link {
  align-self: flex-start;
  margin: 2px 0 0;
  min-height: 32px;
}

.waiting-meta,
.waiting-need,
.arena-group-meta {
  font-size: 0.75rem;
}

.waiting-name .type-badge,
.arena-group .type-badge {
  margin-left: 6px;
  vertical-align: middle;
}

.selected-hint {
  margin: 10px 0 0;
  font-size: 0.8rem;
}

.text-btn {
  margin-left: 8px;
  padding: 0;
  background: none;
  border: none;
  color: var(--color-purple);
  font: inherit;
  font-weight: bold;
  cursor: pointer;
}

.floor {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.arena-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  /* Every arena card the same size */
  height: 190px;
  overflow: hidden;
  padding: 14px;
  border-radius: var(--radius-lg);
  border: 2px solid var(--arena);
  background: #16181f;
  color: var(--color-text);
  text-align: left;
  cursor: pointer;
  font: inherit;
}

.arena-card[aria-disabled="true"] {
  opacity: 0.6;
  cursor: wait;
}

.arena-card.suggested {
  box-shadow: 0 0 0 2px #fbbf24;
}

/* Black on the dark board: light name, gray outline, still darker than White. */
.arena-card.black {
  border-color: #9ca3af;
  background: #0b0c10;
}

.arena-card.black .arena-name {
  color: #f8fafc;
}

.arena-card.black .lane-pill {
  background: #111111;
  color: #f8fafc;
  box-shadow: inset 0 0 0 1px #9ca3af;
}

.arena-card.black .arena-open {
  color: #e5e7eb;
}

.arena-name {
  font-size: 1.1rem;
  font-weight: bold;
  letter-spacing: 1px;
  text-transform: uppercase;
  color: var(--arena);
}

.lane-row {
  display: flex;
  gap: 6px;
}

.lane-pill {
  padding: 2px 8px;
  font-size: 0.7rem;
  font-weight: bold;
  border-radius: 999px;
  background: var(--arena);
  color: var(--arena-text);
}

.arena-open {
  font-size: 0.85rem;
  text-transform: uppercase;
  letter-spacing: 1px;
}

.suggest-tag {
  font-size: 0.7rem;
  font-weight: bold;
  text-transform: uppercase;
}

@media (max-width: 760px) {
  .lanes-layout {
    grid-template-columns: 1fr;
  }

  .floor {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
