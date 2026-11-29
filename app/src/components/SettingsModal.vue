<script setup lang="ts">
  // The signed-in account's settings: venue name, lane TV timeout, and its
  // floor (arenas and lanes) with each lane's TV link.
  import { onMounted, ref } from 'vue'
  import {
    addArena,
    addLane,
    apiErrorMessage,
    getAccount,
    getFloor,
    regenerateLaneLink,
    removeArena,
    removeLane,
    updateAccount,
    updateArena,
    type Floor,
    type FloorArena,
    type FloorLane,
  } from '../api'
  import { tvUrl } from '../displayRoute'
  import { setVenueArenas } from '../venue'

  const emit = defineEmits<{ close: [] }>()

  const floor = ref<Floor | null>(null)
  const venueName = ref('')
  const userName = ref('')
  const idleMinutes = ref(60)
  const loading = ref(true)
  const busy = ref(false)
  const error = ref('')
  const saved = ref('')
  const copied = ref<string | null>(null)

  // New arena form
  const newName = ref('')
  const newColor = ref('#64748b')
  const newLanes = ref(2)

  function showFloor(next: Floor) {
    floor.value = next
    setVenueArenas(next.arenas, next.venue_name)
  }

  async function load() {
    loading.value = true
    error.value = ''
    try {
      const [account, loaded] = await Promise.all([getAccount(), getFloor()])
      venueName.value = account.venue_name
      userName.value = account.user_name
      idleMinutes.value = account.tv_idle_minutes
      showFloor(loaded)
    } catch (e) {
      console.error('Failed to load settings', e)
      error.value = 'Could not load settings.'
    } finally {
      loading.value = false
    }
  }

  async function run(action: () => Promise<void>, fallback: string) {
    error.value = ''
    saved.value = ''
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

  function saveAccount() {
    const minutes = Math.round(Number(idleMinutes.value))
    if (!Number.isFinite(minutes) || minutes < 0 || minutes > 1440) {
      error.value = 'TV timeout must be between 0 and 1440 minutes.'
      return
    }
    void run(async () => {
      const account = await updateAccount({ venue_name: venueName.value, tv_idle_minutes: minutes })
      venueName.value = account.venue_name
      idleMinutes.value = account.tv_idle_minutes
      saved.value = 'Saved.'
      showFloor({ ...(floor.value ?? { arenas: [] }), venue_name: account.venue_name || account.user_name })
    }, 'Failed to save settings.')
  }

  const edit = (action: () => Promise<Floor>, fallback: string) =>
    run(async () => showFloor(await action()), fallback)

  function renameArena(arena: FloorArena, event: Event) {
    const name = (event.target as HTMLInputElement).value.trim()
    if (name && name !== arena.name) void edit(() => updateArena(arena.arena_id, { name }), 'Failed to rename the arena.')
  }

  function recolorArena(arena: FloorArena, event: Event) {
    const color = (event.target as HTMLInputElement).value
    if (color !== arena.color) void edit(() => updateArena(arena.arena_id, { color }), 'Failed to change the color.')
  }

  function submitArena() {
    const name = newName.value.trim()
    if (!name) return
    void edit(async () => {
      const next = await addArena(name, newColor.value, Math.min(Math.max(Math.round(newLanes.value) || 1, 1), 8))
      newName.value = ''
      return next
    }, 'Failed to add the arena.')
  }

  function confirmRemoveArena(arena: FloorArena) {
    if (!window.confirm(`Remove ${arena.name} and its lanes? Their TV links stop working.`)) return
    void edit(() => removeArena(arena.arena_id), 'Failed to remove the arena.')
  }

  function confirmRemoveLane(arena: FloorArena, lane: FloorLane) {
    if (!window.confirm(`Remove ${arena.name} · ${lane.label}? Its TV link stops working.`)) return
    void edit(() => removeLane(lane.lane_id), 'Failed to remove the lane.')
  }

  function confirmRegenerate(arena: FloorArena, lane: FloorLane) {
    if (!window.confirm(`Give ${arena.name} · ${lane.label} a new TV link? The current link stops working.`)) return
    void edit(() => regenerateLaneLink(lane.lane_id), 'Failed to replace the TV link.')
  }

  async function copyLink(lane: FloorLane) {
    const url = tvUrl(lane.lane_uuid)
    try {
      await navigator.clipboard.writeText(url)
      copied.value = lane.lane_id
      setTimeout(() => { if (copied.value === lane.lane_id) copied.value = null }, 2000)
    } catch {
      window.prompt('Copy the TV link:', url)
    }
  }

  onMounted(load)
</script>

<template>
  <Teleport to="body">
    <div class="modal-overlay" @click.self="emit('close')">
      <div class="modal settings" role="dialog" aria-labelledby="settings-title">
        <div class="modal-header">
          <h2 id="settings-title" class="modal-title">Settings</h2>
          <button class="modal-cancel close-btn" @click="emit('close')">Done</button>
        </div>

        <div v-if="loading" class="state-msg">Loading…</div>
        <template v-else>
          <p v-if="error" class="modal-error">{{ error }}</p>

          <section class="section">
            <h3 class="section-title">Venue</h3>
            <label class="modal-label" for="settings-venue">Venue name</label>
            <input id="settings-venue" class="modal-input" v-model="venueName" :placeholder="userName" maxlength="128" :disabled="busy" />
            <label class="modal-label" for="settings-idle">Lane TV timeout (minutes)</label>
            <input id="settings-idle" class="modal-input idle-input" type="number" min="0" max="1440" v-model.number="idleMinutes" :disabled="busy" />
            <p class="hint">A lane TV goes back to "Waiting for match" after this long without a new score. 0 keeps the last match up.</p>
            <div class="row">
              <button class="modal-submit" :disabled="busy" @click="saveAccount">Save</button>
              <span v-if="saved" class="saved">{{ saved }}</span>
            </div>
          </section>

          <section class="section">
            <h3 class="section-title">Floor</h3>
            <p class="hint">Arenas (colors) are what groups are put on; their lanes are where matches are thrown. An arena in use by an open group can't be changed until the group moves or closes.</p>
            <p v-if="!floor?.arenas.length" class="hint">No arenas yet. Add one below.</p>

            <article v-for="arena in floor?.arenas" :key="arena.arena_id" class="arena-card">
              <div class="arena-head">
                <input
                  class="color-input"
                  type="color"
                  :value="arena.color"
                  :aria-label="`${arena.name} color`"
                  :disabled="busy"
                  @change="recolorArena(arena, $event)"
                />
                <input
                  class="modal-input arena-name"
                  :value="arena.name"
                  :aria-label="`${arena.name} name`"
                  maxlength="40"
                  :disabled="busy"
                  @change="renameArena(arena, $event)"
                />
                <button class="outline-pill-btn danger" :disabled="busy" @click="confirmRemoveArena(arena)">Remove</button>
              </div>
              <ul class="lane-list">
                <li v-for="lane in arena.lanes" :key="lane.lane_id" class="lane-row">
                  <span class="lane-chip" :style="{ background: arena.color, color: arena.text_color }">{{ lane.label }}</span>
                  <a class="tv-link" :href="tvUrl(lane.lane_uuid)" target="_blank" rel="noopener">TV link</a>
                  <span class="lane-actions">
                    <button class="outline-pill-btn" :disabled="busy" @click="copyLink(lane)">{{ copied === lane.lane_id ? 'Copied' : 'Copy' }}</button>
                    <button class="outline-pill-btn" :disabled="busy" @click="confirmRegenerate(arena, lane)">New link</button>
                    <button
                      class="outline-pill-btn danger"
                      :disabled="busy || arena.lanes.length === 1"
                      :title="arena.lanes.length === 1 ? 'An arena needs a lane; remove the arena instead' : ''"
                      @click="confirmRemoveLane(arena, lane)"
                    >Remove</button>
                  </span>
                </li>
              </ul>
              <button class="outline-pill-btn add-lane" :disabled="busy || arena.lanes.length >= 8" @click="edit(() => addLane(arena.arena_id), 'Failed to add the lane.')">+ Lane</button>
            </article>

            <div class="add-arena">
              <input class="color-input" type="color" v-model="newColor" aria-label="New arena color" :disabled="busy" />
              <input class="modal-input arena-name" v-model="newName" placeholder="New arena name" maxlength="40" :disabled="busy" @keyup.enter="submitArena" />
              <label class="lanes-count">
                Lanes
                <input class="modal-input count-input" type="number" min="1" max="8" v-model.number="newLanes" :disabled="busy" />
              </label>
              <button class="modal-submit" :disabled="busy || !newName.trim()" @click="submitArena">Add Arena</button>
            </div>
          </section>
        </template>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.settings {
  width: min(720px, 94vw);
  max-height: 88vh;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.close-btn { padding: 6px 14px; font-size: 0.8rem; }

.state-msg { color: #475569; padding: 12px 0; }

.section { display: flex; flex-direction: column; gap: 8px; }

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

.hint { margin: 0; font-size: 0.8rem; color: var(--color-muted); line-height: 1.4; }
.row { display: flex; align-items: center; gap: 10px; }
.saved { font-size: 0.8rem; color: #34d399; }
.idle-input { width: 120px; }

.arena-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  background: var(--color-bg-input);
  border: 1px solid var(--color-bg-secondary);
  border-radius: var(--radius-md);
}

.arena-head, .add-arena {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.arena-name { flex: 1; min-width: 140px; }

.color-input {
  width: var(--touch-min);
  height: var(--touch-min);
  padding: 2px;
  border: 1px solid var(--color-border-input);
  border-radius: 8px;
  background: none;
}

.lane-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; }

.lane-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }

.lane-chip {
  min-width: 70px;
  padding: 4px 10px;
  font-size: 0.75rem;
  font-weight: bold;
  border-radius: 10px;
  text-align: center;
}

.tv-link { font-size: 0.8rem; color: #93c5fd; }

.lane-actions { display: flex; flex-wrap: wrap; gap: 6px; margin-left: auto; }

.lane-actions .outline-pill-btn, .add-lane, .arena-head .outline-pill-btn {
  font-size: 0.75rem;
  padding: 8px 12px;
}

.add-lane { align-self: flex-start; }

.danger { color: #f87171; border-color: #f87171; }

.lanes-count {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 0.8rem;
  color: var(--color-muted);
}

.count-input { width: 70px; }
</style>
