<script setup lang="ts">
  // A lane TV: locked to one lane by its link, it waits for the API to push the
  // lane's state over server-sent events (falling back to polling where
  // EventSource is missing). Styled to read from 10-15 ft: scores only, no pads.
  import { computed, onMounted, onUnmounted, ref } from 'vue'
  import { errorStatus, getTvState, tvStreamUrl, type LaneState } from '../api'
  import type { TvRoundRow, TvThrow } from '../tvSnapshot'

  const props = defineProps<{ laneUuid: string }>()

  const POLL_MS = 3000
  // The cursor hides after this long without moving, so it doesn't sit on the TV
  const CURSOR_IDLE_MS = 3000

  const state = ref<LaneState | null>(null)
  const problem = ref<'unknown' | 'replaced' | 'offline' | null>(null)
  let source: EventSource | null = null
  let pollTimer: ReturnType<typeof setInterval> | null = null

  const cursorIdle = ref(false)
  let cursorTimer: ReturnType<typeof setTimeout> | null = null

  function wakeCursor() {
    cursorIdle.value = false
    if (cursorTimer) clearTimeout(cursorTimer)
    cursorTimer = setTimeout(() => { cursorIdle.value = true }, CURSOR_IDLE_MS)
  }

  const live = computed(() => state.value?.live ?? null)

  const total = (scores: Array<TvThrow | null>) => scores.reduce((sum, t) => sum + (t?.value ?? 0), 0)

  // Round totals and wins for whoever stands on each side this round
  const swapped = computed(() => !!live.value && live.value.leftName !== live.value.player1Name)
  const sideOf = (row: TvRoundRow, side: 'left' | 'right') => {
    const first = (side === 'left') !== swapped.value
    return first ? row.t1 : row.t2
  }
  const wins = computed(() => {
    const counts = { left: 0, right: 0 }
    for (const row of live.value?.roundRows ?? []) {
      if (row.status !== 'p1' && row.status !== 'p2') continue
      const p1Side = swapped.value ? 'right' : 'left'
      const winner = row.status === 'p1' ? p1Side : p1Side === 'left' ? 'right' : 'left'
      counts[winner]++
    }
    return counts
  })
  const playedRows = computed(() => (live.value?.roundRows ?? []).filter(row => row.status !== 'pending'))

  function accept(next: LaneState) {
    state.value = next
    problem.value = null
  }

  async function poll() {
    try {
      accept(await getTvState(props.laneUuid))
    } catch (e) {
      problem.value = errorStatus(e) === 404 ? 'unknown' : 'offline'
    }
  }

  function listen() {
    source = new EventSource(tvStreamUrl(props.laneUuid))
    source.onmessage = message => accept(JSON.parse(message.data) as LaneState)
    source.addEventListener('gone', () => {
      problem.value = 'replaced'
      source?.close()
    })
    // EventSource reconnects by itself; say so while it is down
    source.onerror = () => {
      if (problem.value !== 'replaced') problem.value = 'offline'
    }
  }

  function enterFullscreen() {
    const root = document.documentElement
    if (!document.fullscreenElement && root.requestFullscreen) root.requestFullscreen().catch(() => {})
  }

  onMounted(async () => {
    wakeCursor()
    await poll()
    if (problem.value === 'unknown') return
    if (typeof EventSource === 'undefined') pollTimer = setInterval(poll, POLL_MS)
    else listen()
  })

  onUnmounted(() => {
    if (cursorTimer) clearTimeout(cursorTimer)
    source?.close()
    if (pollTimer) clearInterval(pollTimer)
  })
</script>

<template>
  <div class="tv" :class="{ 'cursor-idle': cursorIdle }" @dblclick="enterFullscreen" @mousemove="wakeCursor" @pointerdown="wakeCursor">
    <div v-if="problem === 'unknown' || problem === 'replaced'" class="tv-message">
      {{ problem === 'unknown' ? 'Unknown TV link' : 'This TV link was replaced' }}
      <small>Ask the front desk for this lane's current link.</small>
    </div>

    <template v-else-if="state">
      <header class="tv-band" :style="{ background: state.arena_color, color: state.arena_text_color }">
        <span class="tv-lane">{{ state.lane_label }}</span>
        <span class="tv-group">{{ live?.eventName || state.group || state.venue }}</span>
      </header>

      <main v-if="live" class="tv-match">
        <div v-for="side in (['left', 'right'] as const)" :key="side" class="tv-side">
          <div class="tv-name">{{ side === 'left' ? live.leftName : live.rightName }}</div>
          <div class="tv-total">{{ total(side === 'left' ? live.leftScores : live.rightScores) }}</div>
          <div class="tv-throws">
            <span
              v-for="(t, i) in (side === 'left' ? live.leftScores : live.rightScores)"
              :key="i"
              class="tv-throw"
              :class="{ empty: !t, drop: t?.drop }"
            >{{ t ? (t.drop ? 'D' : t.value) : '·' }}</span>
          </div>
          <div class="tv-wins">
            <span class="tv-wins-label">Rounds</span> {{ wins[side] }}
          </div>
        </div>
      </main>

      <!-- Nothing being thrown, or no score for the account's TV timeout -->
      <main v-else class="tv-idle">
        <div class="tv-idle-lane">{{ state.lane_label }}</div>
        <div class="tv-idle-note">Waiting for match</div>
      </main>

      <section v-if="live" class="tv-status">
        <span v-if="live.gameWinner" class="tv-winner">{{ live.gameWinner }} wins</span>
        <span v-else-if="live.showTiebreak" class="tv-round">Tie breaker</span>
        <span v-else class="tv-round">Round {{ live.displayRound }} of {{ live.totalRounds }}</span>
        <span v-for="row in playedRows" :key="row.round" class="tv-round-chip">
          R{{ row.round }} {{ sideOf(row, 'left') ?? '–' }}–{{ sideOf(row, 'right') ?? '–' }}
        </span>
      </section>

      <!-- Fixed height: the band never changes size with what it says -->
      <footer class="tv-next">
        <span class="tv-next-text">
          <span class="tv-next-label">Next</span>
          <template v-if="state.next">{{ state.next.player1 }} <span class="tv-vs">vs</span> {{ state.next.player2 }}</template>
          <span v-else class="tv-next-none">None scheduled</span>
        </span>
      </footer>
      <div v-if="problem === 'offline'" class="tv-offline">Reconnecting…</div>
    </template>

    <div v-else class="tv-message">{{ problem === 'offline' ? 'Connecting…' : 'Loading…' }}</div>
  </div>
</template>

<style scoped>
.tv {
  position: fixed;
  inset: 0;
  display: flex;
  flex-direction: column;
  background: #05070b;
  color: #f8fafc;
  font-family: system-ui, -apple-system, 'Segoe UI', sans-serif;
  overflow: hidden;
}

.tv.cursor-idle { cursor: none; }

.tv-band {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 2vw;
  padding: 1.5vh 3vw;
  font-weight: 800;
  text-transform: uppercase;
  letter-spacing: 0.06em;
}

.tv-lane { font-size: clamp(24px, 4vw, 96px); }
.tv-group {
  font-size: clamp(18px, 2.6vw, 64px);
  opacity: 0.9;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tv-match {
  flex: 1;
  display: grid;
  grid-template-columns: 1fr 1fr;
  min-height: 0;
}

.tv-side {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 1.5vh;
  padding: 2vh 2vw;
  min-width: 0;
}

.tv-side + .tv-side { border-left: 4px solid #1e293b; }

.tv-name {
  max-width: 100%;
  font-size: clamp(28px, 5.5vw, 140px);
  font-weight: 800;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tv-total {
  font-size: clamp(72px, 17vw, 420px);
  font-weight: 900;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}

.tv-throws { display: flex; gap: 1.2vw; }

.tv-throw {
  min-width: 1.4em;
  text-align: center;
  font-size: clamp(24px, 4.5vw, 110px);
  font-weight: 800;
  font-variant-numeric: tabular-nums;
  color: #fbbf24;
}

.tv-throw.empty { color: #334155; }
.tv-throw.drop { color: #f87171; }

.tv-wins {
  font-size: clamp(20px, 3vw, 72px);
  font-weight: 700;
  color: #34d399;
}

.tv-wins-label {
  font-size: 0.6em;
  text-transform: uppercase;
  letter-spacing: 0.1em;
  color: #94a3b8;
}

.tv-status {
  display: flex;
  justify-content: center;
  align-items: center;
  flex-wrap: wrap;
  gap: 1vw 2vw;
  padding: 1vh 2vw;
  font-size: clamp(18px, 2.6vw, 64px);
  font-weight: 700;
}

.tv-round { color: #cbd5e1; text-transform: uppercase; letter-spacing: 0.06em; }
.tv-winner { color: #34d399; text-transform: uppercase; }
.tv-round-chip { color: #64748b; font-variant-numeric: tabular-nums; }

.tv-idle {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2vh;
}

.tv-idle-lane { font-size: clamp(40px, 10vw, 260px); font-weight: 900; }
.tv-idle-note {
  font-size: clamp(24px, 4vw, 100px);
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.1em;
  color: #94a3b8;
}

.tv-next {
  flex: none;
  box-sizing: border-box;
  height: clamp(56px, 12vh, 200px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 0 3vw;
  font-size: clamp(22px, 3.6vw, 90px);
  line-height: 1;
  font-weight: 800;
  background: #0f172a;
  color: #fbbf24;
}

.tv-next-text {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tv-next-none { color: #475569; }
.tv-next-label { color: #94a3b8; text-transform: uppercase; font-size: 0.7em; letter-spacing: 0.1em; }
.tv-vs { color: #64748b; font-size: 0.7em; }

.tv-message {
  margin: auto;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2vh;
  text-align: center;
  font-size: clamp(28px, 5vw, 120px);
  font-weight: 800;
  color: #94a3b8;
}

.tv-message small { font-size: 0.45em; font-weight: 600; color: #64748b; }

.tv-offline {
  position: absolute;
  right: 2vw;
  bottom: 2vh;
  padding: 0.4em 0.8em;
  font-size: clamp(14px, 1.6vw, 36px);
  background: #7f1d1d;
  color: #fecaca;
  border-radius: 8px;
}
</style>
