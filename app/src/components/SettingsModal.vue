<script setup lang="ts">
  // The signed-in User's settings: venue name, lane TV timeout, default
  // Ruleset, booking system, and its lanes (arenas and their lanes) with each lane's TV link.
  import { computed, onMounted, ref } from 'vue'
  import {
    addArena,
    addLane,
    apiErrorMessage,
    changePassword,
    clearBookingSettings,
    failureForLog,
    getAccount,
    getBookingSettings,
    getFloor,
    regenerateLaneLink,
    removeArena,
    removeLane,
    saveBookingSettings,
    testBooking,
    updateAccount,
    updateArena,
    type BookingSettings,
    type Floor,
    type FloorArena,
    type FloorLane,
  } from '../api'
  import { config } from '../config'
  import { setDefaultRuleset } from '../defaultRuleset'
  import { DEFAULT_RULESET, RULESET_CHOICES, rulesetOrDefault, type Ruleset } from '../scoring/rules'
  import { setCookie } from '../cookies'
  import { tvUrl } from '../displayRoute'
  import { setVenueArenas } from '../venue'

  const emit = defineEmits<{ close: [] }>()

  const floor = ref<Floor | null>(null)
  const venueName = ref('')
  const userName = ref('')
  const idleMinutes = ref(60)
  // Where a new Event and a new Casual Match start; saved as soon as it's picked
  const defaultRulesetChoice = ref<Ruleset>(DEFAULT_RULESET)
  const rulesetSaved = ref('')
  const loading = ref(true)
  const busy = ref(false)
  const error = ref('')
  const saved = ref('')
  const copied = ref<string | null>(null)

  // Password
  const currentPassword = ref('')
  const newPassword = ref('')
  const confirmPassword = ref('')
  const passwordResult = ref('')

  function submitPassword() {
    passwordResult.value = ''
    if (newPassword.value.length < 8) { error.value = 'The new password needs at least 8 characters.'; return }
    if (newPassword.value !== confirmPassword.value) { error.value = "The new passwords don't match."; return }
    void run(async () => {
      const token = await changePassword(currentPassword.value, newPassword.value)
      // Other devices are signed out; this one carries on with the new token
      setCookie('access_token', token.access_token, token.expires_in)
      setCookie('token_type', token.token_type, token.expires_in)
      setCookie('token_issued_at', String(Date.now()), token.expires_in)
      currentPassword.value = newPassword.value = confirmPassword.value = ''
      passwordResult.value = 'Password changed. Other devices have been signed out.'
    }, 'Failed to change the password.')
  }

  // Booking system. Checkfront and TripWorks import Events; any other name is kept.
  const booking = ref<BookingSettings | null>(null)
  const systemName = ref('')
  const cfUrl = ref('')
  const cfKey = ref('')
  const cfSecret = ref('')
  const cfFields = ref('')
  const cfResult = ref('')
  const newWebhookKey = ref<string | null>(null)
  const webhookUrl = () => `${config.apiUrl || location.origin}${booking.value?.webhook_path ?? ''}` // glossary-ok

  function bookingKind(name: string): '' | 'checkfront' | 'tripworks' | 'other' {
    const key = name.trim().toLowerCase()
    if (!key) return ''
    if (key === 'checkfront') return 'checkfront'
    if (key === 'tripworks' || key === 'trip works') return 'tripworks'
    return 'other'
  }

  const kind = () => bookingKind(systemName.value)

  // Stored credentials the server can't decrypt any more
  const unreadable = computed(() => booking.value?.unreadable_credentials ?? [])
  const unreadableApi = computed(() => [
    ...(unreadable.value.includes('api_key') ? ['API key'] : []),
    ...(unreadable.value.includes('api_secret') ? ['API secret'] : []),
  ])
  const webhookKeyUnreadable = computed(() => unreadable.value.includes('webhook_key'))

  function showBooking(settings: BookingSettings) {
    booking.value = settings
    systemName.value = settings.system_name ?? ''
    cfUrl.value = settings.api_url ?? ''
    cfKey.value = ''
    cfFields.value = settings.player_field_keys ?? ''
    cfSecret.value = ''
  }

  function saveBooking(newKey = false) {
    if (!systemName.value.trim()) {
      error.value = 'Enter the booking system this venue uses, such as Checkfront or TripWorks.'
      return
    }
    if (newKey && !window.confirm('Make a new webhook key? Checkfront needs the new key before its next webhook works.')) return
    void run(async () => {
      const saved = await saveBookingSettings({
        system_name: systemName.value.trim(),
        api_url: cfUrl.value.trim(),
        api_key: cfKey.value.trim(),
        api_secret: cfSecret.value,
        player_field_keys: cfFields.value,
        new_webhook_key: newKey,
      })
      newWebhookKey.value = saved.webhook_key ?? null
      showBooking(saved)
      cfResult.value = 'Saved.'
    }, 'Failed to save the booking settings.')
  }

  function runBookingTest() {
    cfResult.value = 'Testing…'
    void run(async () => {
      try {
        const result = await testBooking()
        cfResult.value = `Connected: ${result.bookings_today} booking${result.bookings_today === 1 ? '' : 's'} today.`
      } catch (e) {
        cfResult.value = ''
        throw e
      }
    }, 'The booking system refused the connection.')
  }

  function removeBooking() {
    if (!window.confirm('Remove this Venue\'s booking credentials? Bookings stop importing.')) return
    void run(async () => {
      showBooking(await clearBookingSettings())
      newWebhookKey.value = null
      cfResult.value = 'Removed.'
    }, 'Failed to remove the booking settings.')
  }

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
      const [account, loaded, cf] = await Promise.all([getAccount(), getFloor(), getBookingSettings()])
      showBooking(cf)
      venueName.value = account.venue_name
      userName.value = account.user_name
      idleMinutes.value = account.tv_idle_minutes
      defaultRulesetChoice.value = rulesetOrDefault(account.default_ruleset)
      setDefaultRuleset(account.default_ruleset)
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
      // This also sends passwords and booking credentials
      console.error(fallback, failureForLog(e))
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

  function saveDefaultRuleset() {
    rulesetSaved.value = ''
    void run(async () => {
      const account = await updateAccount({ default_ruleset: defaultRulesetChoice.value })
      defaultRulesetChoice.value = rulesetOrDefault(account.default_ruleset)
      setDefaultRuleset(account.default_ruleset)
      rulesetSaved.value = 'Saved.'
    }, 'Failed to save the default Ruleset.')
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
    <div class="modal-overlay">
      <div class="modal settings" role="dialog" aria-labelledby="settings-title">
        <button type="button" class="modal-close" aria-label="Close" @click="emit('close')">✕</button>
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
            <h3 class="section-title">Scoring</h3>
            <label class="modal-label" for="settings-ruleset">Default Ruleset</label>
            <div class="row">
              <select id="settings-ruleset" class="modal-input ruleset-select" v-model="defaultRulesetChoice" :disabled="busy" @change="saveDefaultRuleset">
                <option v-for="choice in RULESET_CHOICES" :key="choice.value" :value="choice.value">{{ choice.name }}</option>
              </select>
              <span v-if="rulesetSaved" class="saved">{{ rulesetSaved }}</span>
            </div>
            <p class="hint">New Events and new Casual Matches start on this Ruleset, on every Client signed in to this User. Existing Events and Matches keep theirs.</p>
          </section>

          <section class="section">
            <h3 class="section-title">Password</h3>
            <form class="password-form" @submit.prevent="submitPassword">
              <label class="modal-label" for="pw-current">Current password</label>
              <input id="pw-current" class="modal-input" type="password" v-model="currentPassword" autocomplete="current-password" :disabled="busy" />
              <label class="modal-label" for="pw-new">New password</label>
              <input id="pw-new" class="modal-input" type="password" v-model="newPassword" autocomplete="new-password" minlength="8" :disabled="busy" />
              <label class="modal-label" for="pw-confirm">New password again</label>
              <input id="pw-confirm" class="modal-input" type="password" v-model="confirmPassword" autocomplete="new-password" :disabled="busy" />
              <div class="row">
                <button class="modal-submit" type="submit" :disabled="busy || !currentPassword || !newPassword">Change Password</button>
                <span v-if="passwordResult" class="saved">{{ passwordResult }}</span>
              </div>
              <p class="hint">Every other device signed in to this account is signed out.</p>
            </form>
          </section>

          <section class="section">
            <h3 class="section-title">Booking system</h3>
            <p class="hint">Bookings from this Venue's system become Events. Type the system this Venue uses, then its API details. Leave the name blank if the Venue doesn't use one.</p>
            <p v-if="unreadableApi.length" class="hint warn">The stored {{ unreadableApi.join(' and ') }} can't be read any more. Enter {{ unreadableApi.length > 1 ? 'them' : 'it' }} again.</p>
            <p v-if="webhookKeyUnreadable" class="hint warn">The stored webhook key can't be read any more, so Checkfront's webhooks are refused. Tap New Webhook Key, then copy the new key into Checkfront.</p>
            <label class="modal-label" for="bk-system">Booking system</label>
            <input id="bk-system" class="modal-input" v-model="systemName" placeholder="Name of the booking system" maxlength="80" autocomplete="off" :disabled="busy" />
            <label class="modal-label" for="cf-url">API URL</label>
            <input
              id="cf-url"
              class="modal-input"
              v-model="cfUrl"
              placeholder="https://"
              autocomplete="off"
              :disabled="busy"
            />
            <label class="modal-label" for="cf-key">API key</label>
            <input
              id="cf-key"
              class="modal-input"
              type="password"
              v-model="cfKey"
              autocomplete="new-password"
              :placeholder="booking?.has_api_key ? 'Stored. Leave blank to keep it' : ''"
              :disabled="busy"
            />
            <label class="modal-label" for="cf-secret">API secret</label>
            <input
              id="cf-secret"
              class="modal-input"
              type="password"
              v-model="cfSecret"
              autocomplete="new-password"
              :placeholder="booking?.has_secret ? 'Stored. Leave blank to keep it' : 'Optional when the key is a bearer token'"
              :disabled="busy"
            />
            <p class="hint">The API key and secret are never shown again. Changing the system or the API URL removes them, so enter them again.</p>
            <label class="modal-label" for="cf-fields">Thrower name fields (optional)</label>
            <input
              id="cf-fields"
              class="modal-input"
              v-model="cfFields"
              placeholder="Comma-separated field names, if the system has them"
              :disabled="busy"
            />
            <div class="cf-actions">
              <button class="cf-btn primary" :disabled="busy || !systemName.trim()" @click="saveBooking()">Save</button>
              <button class="cf-btn" :disabled="busy || !booking?.configured" @click="runBookingTest">Test Connection</button>
              <button v-if="kind() === 'checkfront'" class="cf-btn" :disabled="busy || !(booking?.has_webhook_key || webhookKeyUnreadable)" @click="saveBooking(true)">New Webhook Key</button>
              <button class="cf-btn danger" :disabled="busy || !(booking?.configured || booking?.has_webhook_key || booking?.system_name)" @click="removeBooking">Remove</button>
            </div>
            <span v-if="cfResult" class="saved">{{ cfResult }}</span>
            <div v-if="newWebhookKey" class="webhook-key">
              <strong>Webhook key:</strong> <code>{{ newWebhookKey }}</code>
              <span class="hint">Copy it into the booking system now (header <code>X-Checkfront-Webhook-Key</code>). It won't be shown again.</span>
            </div>
            <p v-if="kind() === 'checkfront' && (booking?.has_webhook_key || newWebhookKey)" class="hint">Webhook URL: <code>{{ webhookUrl() }}</code></p>
          </section>

          <section class="section">
            <h3 class="section-title">Lanes</h3>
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
  width: clamp(min(720px, 94vw), 80vw, 1440px);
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
.password-form { display: flex; flex-direction: column; gap: 8px; }

.cf-actions {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
  gap: 8px;
}

.cf-btn {
  min-height: var(--touch-min);
  padding: 0 12px;
  font: inherit;
  font-size: 0.85rem;
  font-weight: bold;
  color: var(--color-purple);
  background: transparent;
  border: 1px solid var(--color-purple);
  border-radius: var(--radius-md);
  cursor: pointer;
  white-space: nowrap;
}

.cf-btn:hover:not(:disabled) { background: var(--color-purple-soft); }
.cf-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.cf-btn.primary { color: #fff; background: var(--color-purple-strong); border-color: var(--color-purple-strong); }
.cf-btn.primary:hover:not(:disabled) { background: var(--color-purple-strong-hover); }
.cf-btn.danger { color: #f87171; border-color: #f87171; }
.cf-btn.danger:hover:not(:disabled) { background: #3b1212; }
.hint.warn { color: #fbbf24; }
.hint code, .webhook-key code { color: var(--color-text); overflow-wrap: anywhere; }

.webhook-key {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  font-size: 0.85rem;
  color: var(--color-text);
  background: #022c22;
  border: 1px solid #10b981;
  border-radius: var(--radius-md);
  user-select: text;
}
.saved { font-size: 0.8rem; color: #34d399; }
.idle-input { width: 120px; }
.ruleset-select { width: 200px; max-width: 100%; }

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
