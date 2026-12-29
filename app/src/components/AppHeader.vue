<script setup lang="ts">
  import { ref, onMounted, onUnmounted, watch } from 'vue'
  import {
    login,
    getActiveCheckfrontEvents,
    getBookingStatus,
    syncBookings,
    errorDetail,
    errorStatus,
    failureForLog,
    type ApiEvent,
    type BookingStatus,
  } from '../api'
  import type { SelectMatchPayload } from '../match'
  import { getCookie, setCookie, deleteCookie } from '../cookies'
  import { getOrCreateClientId } from '../clientId'
  import EventsModal from './EventsModal.vue'
  import LanesBoard from './LanesBoard.vue'
  import SettingsModal from './SettingsModal.vue'
  import { arenaLabel, reloadVenue } from '../venue'
  import { useEventsModal } from '../composables/useEventsModal'

  const clientId = getOrCreateClientId()
  const shortClientId = clientId.slice(0, 8)

  /** The event of the match on the scoreboard, shown in the middle of the bar */
  const props = defineProps<{
    title?: string
    /** The event of the match on the scoreboard: the title opens it */
    titleEventId?: string | null
    /** The lane that match is on, shown after the event name */
    titleLane?: string
  }>()

  const emit = defineEmits<{
    openConfig: []
    selectMatch: [payload: SelectMatchPayload]
    selectGroup: [group: ApiEvent | null]
    rosterChanged: [event: ApiEvent]
    eventDeleted: [eventId: string]
  }>()

  const showLogin = ref(false)
  const showMenu = ref(false)
  const username = ref('')
  const password = ref('')
  const error = ref('')
  const loading = ref(false)
  const loggedInUser = ref(getCookie('username') ?? '')
  const { showEvents, eventsInitialId, openEvents, closeEvents } = useEventsModal()
  const showLanes = ref(false)
  const showSettings = ref(false)

  const checkfrontGroups = ref<ApiEvent[]>([])
  const selectedGroupId = ref('')
  const groupSearch = ref('')
  const groupsLoading = ref(false)
  const checkfrontStatus = ref<BookingStatus | null>(null)
  const syncLoading = ref(false)
  const syncMessage = ref('')
  let groupsPollTimer: ReturnType<typeof setInterval> | null = null
  let syncMessageTimer: ReturnType<typeof setTimeout> | null = null
  let groupSearchTimer: ReturnType<typeof setTimeout> | null = null

  const todayLabel = new Date().toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' })

  function groupLabel(event: ApiEvent) {
    const where = arenaLabel(event.arena_ids)
    const place = where ? ` · ${where}` : ''
    const code = event.checkfront_booking_code ? ` · ${event.checkfront_booking_code}` : ''
    const count = event.players?.length ?? 0
    return `${event.event_name}${place} (${count} players${code})`
  }

  async function loadCheckfrontStatus() {
    if (!loggedInUser.value) return
    try {
      checkfrontStatus.value = await getBookingStatus()
    } catch (e) {
      console.error('Failed to load Checkfront status', e)
      checkfrontStatus.value = null
    }
  }

  function showSyncMessage(message: string) {
    syncMessage.value = message
    if (syncMessageTimer) clearTimeout(syncMessageTimer)
    syncMessageTimer = setTimeout(() => {
      syncMessage.value = ''
    }, 12000)
  }

  async function syncCheckfront() {
    syncLoading.value = true
    syncMessage.value = ''
    try {
      const result = await syncBookings()
      showSyncMessage(`Synced ${result.synced} · skipped ${result.skipped} · failed ${result.failed}`)
      await loadCheckfrontGroups()
      await loadCheckfrontStatus()
      // Keep Match Settings + open Events detail aligned with refreshed Checkfront rosters
      if (selectedGroupId.value) {
        const group = checkfrontGroups.value.find(g => g.event_id === selectedGroupId.value) ?? null
        emit('selectGroup', group)
        if (group?.event_id && showEvents.value) {
          openEvents(group.event_id)
        }
      }
    } catch (e) {
      console.error('Booking sync failed', e)
      const detail = errorDetail(e)
      const name = checkfrontStatus.value?.system_name || 'Booking'
      if (errorStatus(e) === 503) {
        showSyncMessage(`${name} credentials are not configured for this Venue.`)
      } else if (typeof detail === 'string') {
        showSyncMessage(detail)
      } else {
        showSyncMessage(`${name} sync failed. Check the API details in Settings.`)
      }
    } finally {
      syncLoading.value = false
    }
  }

  async function loadCheckfrontGroups() {
    if (!loggedInUser.value) return
    groupsLoading.value = true
    try {
      const q = groupSearch.value.trim()
      const groups = await getActiveCheckfrontEvents(q ? { q } : undefined)
      checkfrontGroups.value = groups
      if (selectedGroupId.value && !groups.some(g => g.event_id === selectedGroupId.value)) {
        selectedGroupId.value = ''
        emit('selectGroup', null)
      }
    } catch (e) {
      // Keep last known groups if refresh fails mid-shift
      console.error('Failed to refresh Checkfront groups; keeping the last known list', e)
    } finally {
      groupsLoading.value = false
    }
  }

  function onGroupSearchInput() {
    if (groupSearchTimer) clearTimeout(groupSearchTimer)
    groupSearchTimer = setTimeout(loadCheckfrontGroups, 300)
  }

  function onGroupChange() {
    const group = checkfrontGroups.value.find(g => g.event_id === selectedGroupId.value) ?? null
    emit('selectGroup', group)
    // Open the Checkfront event roster so Players matches the selected booking
    if (group?.event_id) {
      openEvents(group.event_id)
    }
  }

  function startGroupsPoll() {
    stopGroupsPoll()
    groupsPollTimer = setInterval(loadCheckfrontGroups, 30000)
  }

  function stopGroupsPoll() {
    if (groupsPollTimer) {
      clearInterval(groupsPollTimer)
      groupsPollTimer = null
    }
  }

  watch(loggedInUser, (user) => {
    if (user) {
      loadCheckfrontStatus()
      loadCheckfrontGroups()
      startGroupsPoll()
    } else {
      stopGroupsPoll()
      checkfrontGroups.value = []
      selectedGroupId.value = ''
      groupSearch.value = ''
      checkfrontStatus.value = null
      syncMessage.value = ''
      emit('selectGroup', null)
    }
  }, { immediate: true })

  onMounted(() => {
    if (loggedInUser.value) {
      loadCheckfrontStatus()
      loadCheckfrontGroups()
    }
  })

  onUnmounted(() => {
    stopGroupsPoll()
    if (syncMessageTimer) clearTimeout(syncMessageTimer)
    if (groupSearchTimer) clearTimeout(groupSearchTimer)
  })

  function onEventsClose() {
    closeEvents()
    loadCheckfrontGroups()
  }

  // Settings may have just connected (or removed) Checkfront
  function openMenu() {
    showMenu.value = true
    void loadCheckfrontStatus().then(() => {
      if (checkfrontStatus.value?.configured) void loadCheckfrontGroups()
    })
  }

  function openLanes() {
    showLanes.value = true
  }

  function onLanesClose() {
    showLanes.value = false
    loadCheckfrontGroups()
  }

  function openEventFromLanes(eventId: string) {
    showLanes.value = false
    openEvents(eventId)
  }

  function openLogin() {
    username.value = ''
    password.value = ''
    error.value = ''
    showLogin.value = true
  }

  function logout() {
    deleteCookie('access_token')
    deleteCookie('token_type')
    deleteCookie('username')
    deleteCookie('token_issued_at')
    loggedInUser.value = ''
    void reloadVenue()
  }

  async function submitLogin() {
    error.value = ''
    loading.value = true
    try {
      const data = await login(username.value, password.value)
      setCookie('access_token', data.access_token, data.expires_in)
      setCookie('token_type', data.token_type, data.expires_in)
      setCookie('username', username.value, data.expires_in)
      setCookie('token_issued_at', String(Date.now()), data.expires_in)
      loggedInUser.value = username.value
      showLogin.value = false
      // This account's own floor replaces the default layout
      void reloadVenue()
    } catch (e) {
      const status = errorStatus(e)
      if (status === 401) {
        // Expected: wrong credentials, already explained to the user
        error.value = 'Wrong password. Please check your password and try again.'
      } else if (status !== undefined) {
        console.error('Login failed:', failureForLog(e))
        const detail = errorDetail(e)
        error.value = typeof detail === 'string' ? detail : 'Login failed. Please try again.'
      } else {
        console.error('Login failed:', failureForLog(e))
        error.value = 'Could not reach the server.'
      }
    } finally {
      loading.value = false
    }
  }
</script>

<template>
  <header class="app-header">
    <button
      v-if="loggedInUser"
      class="menu-btn"
      type="button"
      aria-label="Menu"
      @click="openMenu"
    >Menu</button>
    <template v-else>
      <button class="auth-btn login-btn" @click="openLogin">Log In</button>
    </template>
    <button
      v-if="title && titleEventId"
      class="header-title header-link"
      type="button"
      :aria-label="`Back to ${title}`"
      @click="openEvents(props.titleEventId)"
    >{{ title }}<span v-if="titleLane" class="header-lane"> · {{ titleLane }}</span></button>
    <span v-else class="header-title">{{ title }}<span v-if="titleLane" class="header-lane"> · {{ titleLane }}</span></span>
    <button class="config-btn" aria-label="Match settings" @click="emit('openConfig')">&#9881;</button>
  </header>

  <Teleport to="body">
    <div v-if="showMenu" class="modal-overlay">
      <div class="modal menu-sheet" role="dialog" aria-label="Menu">
        <button type="button" class="modal-close" aria-label="Close" @click="showMenu = false">✕</button>
        <button class="modal-submit" type="button" @click="showMenu = false; openLanes()">Lanes</button>
        <button class="modal-submit" type="button" @click="showMenu = false; openEvents()">Events</button>
        <button class="modal-submit" type="button" @click="showMenu = false; showSettings = true">Settings</button>
        <!-- Bookings only for a venue with Checkfront set up -->
        <label v-if="checkfrontStatus?.configured" class="group-picker">
          <span class="group-picker-label" :title="`Bookings for ${todayLabel}`">Today</span>
          <input
            class="group-search-input"
            v-model="groupSearch"
            type="search"
            placeholder="Search booking or player…"
            :disabled="groupsLoading"
            @input="onGroupSearchInput"
          />
          <select
            class="group-picker-select"
            v-model="selectedGroupId"
            @change="onGroupChange"
            :disabled="groupsLoading && checkfrontGroups.length === 0"
          >
            <option value="">
              {{ groupsLoading ? 'Loading today…' : (checkfrontGroups.length ? 'Select booking…' : (groupSearch ? 'No matches today' : 'No bookings today')) }}
            </option>
            <option v-for="group in checkfrontGroups" :key="group.event_id" :value="group.event_id">
              {{ groupLabel(group) }}
            </option>
          </select>
        </label>
        <button
          v-if="checkfrontStatus?.configured"
          class="auth-btn sync-btn"
          type="button"
          :disabled="syncLoading"
          @click="syncCheckfront"
        >{{ syncLoading ? 'Syncing…' : (checkfrontStatus?.system_name ? `Sync ${checkfrontStatus.system_name}` : 'Sync') }}</button>
        <p v-if="checkfrontStatus?.configured && syncMessage" class="sync-message">{{ syncMessage }}</p>
        <p class="menu-user">{{ loggedInUser }} · {{ shortClientId }}</p>
        <div class="modal-actions">
          <button class="modal-cancel" type="button" @click="logout(); showMenu = false">Log Out</button>
          <button class="modal-submit" type="button" @click="showMenu = false">Done</button>
        </div>
      </div>
    </div>
  </Teleport>

  <EventsModal
    v-if="showEvents"
    :key="eventsInitialId ?? 'events-list'"
    :initialEventId="eventsInitialId"
    @close="onEventsClose"
    @selectMatch="emit('selectMatch', $event)"
    @rosterChanged="emit('rosterChanged', $event)"
    @eventDeleted="emit('eventDeleted', $event)"
  />
  <LanesBoard v-if="showLanes" @close="onLanesClose" @openEvent="openEventFromLanes" />
  <SettingsModal v-if="showSettings" @close="showSettings = false" />

  <Teleport to="body">
    <div v-if="showLogin" class="modal-overlay">
      <div class="modal" role="dialog" aria-labelledby="login-title">
        <button type="button" class="modal-close" aria-label="Close" @click="showLogin = false">✕</button>
        <h2 id="login-title" class="modal-title">Log In</h2>

        <label class="modal-label" for="login-username">Username</label>
        <input
          id="login-username"
          class="modal-input"
          v-model="username"
          placeholder="Username"
          autocomplete="username"
          :disabled="loading"
        />

        <label class="modal-label" for="login-password">Password</label>
        <input
          id="login-password"
          class="modal-input"
          type="password"
          v-model="password"
          placeholder="Password"
          autocomplete="current-password"
          :disabled="loading"
          @keyup.enter="submitLogin"
        />

        <p v-if="error" class="modal-error">{{ error }}</p>

        <div class="modal-actions">
          <button class="modal-cancel" @click="showLogin = false" :disabled="loading">Cancel</button>
          <button class="modal-submit" @click="submitLogin" :disabled="loading">
            {{ loading ? 'Logging in…' : 'Log In' }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.header-lane { color: #60a5fa; }

.header-link {
  background: none;
  border: none;
  font-family: inherit;
  cursor: pointer;
  text-decoration: underline;
  text-decoration-color: #34d39966;
  text-underline-offset: 4px;
}

.header-title {
  flex: 1;
  min-width: 0;
  padding: 0 12px;
  text-align: center;
  font-size: 0.85rem;
  font-weight: bold;
  text-transform: uppercase;
  letter-spacing: 2px;
  color: #34d399;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.app-header {
  position: sticky;
  top: 0;
  z-index: 50;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  min-height: 52px;
  background: #13151c;
  border-bottom: 1px solid #1e293b;
}

.menu-btn {
  min-height: var(--touch-min);
  padding: 8px 14px;
  border: 1px solid #334155;
  border-radius: var(--radius-sm);
  background: #1e293b;
  color: #e2e8f0;
  font: inherit;
  font-weight: bold;
}

.menu-sheet {
  width: min(420px, 94vw);
  gap: 12px;
  /* No title row: leave the ✕ its own space */
  padding-top: calc(var(--touch-min) + 12px);
}

.menu-sheet .group-picker {
  flex-direction: column;
  align-items: stretch;
}

.menu-sheet .group-search-input,
.menu-sheet .group-picker-select {
  width: 100%;
  max-width: none;
}

.menu-user {
  margin: 0;
  font-size: 0.8rem;
  color: var(--color-muted);
}

.group-picker {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex-wrap: wrap;
}

.group-search-input {
  width: min(200px, 40vw);
  min-height: var(--touch-min);
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  border: 1px solid #334155;
  background: var(--color-bg-input);
  color: var(--color-text);
  font: inherit;
}

.group-search-input::placeholder {
  color: var(--color-muted);
}

.group-picker-label {
  font-size: 0.75rem;
  font-weight: bold;
  text-transform: uppercase;
  color: var(--color-muted);
  flex-shrink: 0;
}

.group-picker-select {
  min-width: min(180px, 40vw);
  max-width: min(420px, 70vw);
  min-height: var(--touch-min);
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  border: 1px solid #334155;
  background: var(--color-bg-input);
  color: var(--color-text);
  font: inherit;
}

.config-btn {
  width: var(--touch-min);
  height: var(--touch-min);
  min-width: var(--touch-min);
  min-height: var(--touch-min);
  font-size: 1.1rem;
  background: var(--color-bg-secondary);
  color: var(--color-purple);
  border: none;
  border-radius: 50%;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  margin-left: 4px;
}

.config-btn:hover {
  background: var(--color-bg-secondary-hover);
}

.client-id-chip {
  font-size: 0.75rem;
  font-family: monospace;
  color: var(--color-muted);
  padding: 6px 10px;
  background: var(--color-bg-secondary);
  border-radius: var(--radius-sm);
  cursor: default;
}

.logged-in-user {
  font-size: 0.875rem;
  font-weight: bold;
  color: var(--color-purple);
  padding: 6px 12px;
  background: var(--color-purple-soft);
  border: 1px solid var(--color-purple-edge);
  border-radius: var(--radius-sm);
}

.sync-message {
  font-size: 0.75rem;
  color: var(--color-muted);
  max-width: min(320px, 60vw);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

@media (max-width: 720px) {
  .app-header {
    padding: 8px 12px;
  }

  .header-left {
    width: 100%;
  }

  .group-picker {
    width: 100%;
  }

  .group-search-input,
  .group-picker-select {
    width: 100%;
    max-width: none;
  }

  .logged-in-user {
    display: none;
  }
}
</style>
