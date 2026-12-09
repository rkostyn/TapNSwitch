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

  // Round totals for whoever stands on each side this round
  const swapped = computed(() => !!live.value && live.value.leftName !== live.value.player1Name)
  const sideOf = (row: TvRoundRow, side: 'left' | 'right') => {
    const first = (side === 'left') !== swapped.value
    return first ? row.t1 : row.t2
  }
  // The notice line above the scores. It shows the axe being thrown; it is
  // the one place for any other notice the TV needs to give, and keeps its
  // height even when empty so nothing moves.
  // A font size that fits ``text`` on one line in ``widthVw`` of the screen,
  // capped at the usual size. Bold letters run about 0.62em wide; a name that
  // still doesn't fit wraps (see .fits) rather than being cut off.
  function fitted(text: string, widthVw: number, maxVw: number, maxVh: number, minPx: number, maxPx: number) {
    const chars = Math.max(text.length, 1)
    const fitVw = (widthVw / (chars * 0.62)).toFixed(2)
    return { fontSize: `clamp(${minPx}px, min(${maxVw}vw, ${maxVh}vh, ${fitVw}vw), ${maxPx}px)` }
  }

  // Rounds each thrower took, for the winner panel ("2 – 1", winner first)
  const roundsScore = computed(() => {
    const match = live.value
    if (!match?.gameWinner) return null
    let p1 = 0
    let p2 = 0
    for (const row of match.roundRows) {
      if (row.status === 'p1') p1++
      else if (row.status === 'p2') p2++
    }
    // Level on rounds: the tie breaker decided it
    if (p1 === p2) return `Rounds ${p1} – ${p2} · won the tie breaker`
    const winnerIsP1 = match.gameWinner === match.player1Name
    return `Rounds ${winnerIsP1 ? `${p1} – ${p2}` : `${p2} – ${p1}`}`
  })

  const notice = computed(() => {
    const match = live.value
    if (!match) return ''
    if (match.gameWinner) return `${match.gameWinner} wins`
    const thrown = (scores: Array<TvThrow | null>) => scores.filter(Boolean).length
    const slots = Math.max(match.leftScores.length, match.rightScores.length)
    // Both throwers throw axe n before anyone throws axe n + 1
    const done = Math.min(thrown(match.leftScores), thrown(match.rightScores))
    if (match.showTiebreak) return `Tie breaker · Axe ${done + 1}`
    if (slots && done >= slots) return `Round ${match.displayRound} complete`
    return `Axe ${done + 1} of ${slots}`
  })
  // The rounds table: one row per side, as they stand on the TV this round
  const tableSides = computed(() => (live.value
    ? [{ side: 'left' as const, name: live.value.leftName }, { side: 'right' as const, name: live.value.rightName }]
    : []))
  const wonBy = (row: TvRoundRow, side: 'left' | 'right') => {
    if (row.status !== 'p1' && row.status !== 'p2') return false
    const p1Side = swapped.value ? 'right' : 'left'
    return (row.status === 'p1') === (side === p1Side)
  }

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

      <div class="tv-notice" role="status" aria-live="polite" :style="fitted(notice, 82, 3, 4.5, 12, 72)">{{ notice }}</div>

      <main v-if="live" class="tv-match">
        <div v-for="side in (['left', 'right'] as const)" :key="side" class="tv-side">
          <div class="tv-name fits" :style="fitted(side === 'left' ? live.leftName : live.rightName, 44, 5.5, 9, 18, 160)">
            {{ side === 'left' ? live.leftName : live.rightName }}
          </div>
          <div class="tv-total">{{ total(side === 'left' ? live.leftScores : live.rightScores) }}</div>
          <div class="tv-throws">
            <span
              v-for="(t, i) in (side === 'left' ? live.leftScores : live.rightScores)"
              :key="i"
              class="tv-throw"
              :class="{ empty: !t, drop: t?.drop }"
            >{{ t ? (t.drop ? 'D' : t.value) : '·' }}</span>
          </div>
        </div>
      </main>

      <!-- Nothing being thrown, or no score for the account's TV timeout -->
      <main v-else class="tv-idle">
        <div class="tv-idle-lane">{{ state.lane_label }}</div>
        <div class="tv-idle-note">Waiting for match</div>
        <div v-if="state.next" class="tv-status-line">
          <span class="tv-next">
            <span class="tv-next-label">Next</span>
            <span class="tv-next-match">{{ state.next.player1 }} vs {{ state.next.player2 }}</span>
          </span>
        </div>
      </main>

      <section v-if="live" class="tv-status">
        <!-- Round name and who is next on this lane, on one line -->
        <div class="tv-status-line">
          <span v-if="live.gameWinner" class="tv-winner">{{ live.gameWinner }} wins</span>
          <span v-else-if="live.showTiebreak" class="tv-round">Tie breaker</span>
          <span v-else class="tv-round">Round {{ live.displayRound }} of {{ live.totalRounds }}</span>
          <span v-if="state.next" class="tv-sep" aria-hidden="true">·</span>
          <span v-if="state.next" class="tv-next">
            <span class="tv-next-label">Next</span>
            <span class="tv-next-match">{{ state.next.player1 }} vs {{ state.next.player2 }}</span>
          </span>
        </div>

        <!-- Who won each round, as on the scoring screen -->
        <table class="tv-rounds">
          <thead>
            <tr>
              <th class="corner"></th>
              <th
                v-for="row in live.roundRows"
                :key="row.round"
                class="round-head"
                :class="{ current: row.round === live.displayRound && !live.gameWinner && !live.showTiebreak }"
              >Round {{ row.round }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="entry in tableSides" :key="entry.side">
              <th class="player-head">{{ entry.name }}</th>
              <td
                v-for="row in live.roundRows"
                :key="row.round"
                :class="{ winner: wonBy(row, entry.side), pending: row.status === 'pending' }"
              >{{ sideOf(row, entry.side) ?? '–' }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- The winner, over most of the screen until the next match starts -->
      <div v-if="live?.gameWinner" class="tv-winner-panel" role="status" aria-live="polite">
        <div class="tv-winner-card">
          <div class="tv-winner-label">Winner</div>
          <div class="tv-winner-name fits" :style="fitted(live.gameWinner, 78, 11, 22, 28, 320)">{{ live.gameWinner }}</div>
          <div v-if="roundsScore" class="tv-winner-score">{{ roundsScore }}</div>
          <div v-if="state.next" class="tv-winner-next">
            <span class="tv-next-label">Next</span> {{ state.next.player1 }} vs {{ state.next.player2 }}
          </div>
        </div>
      </div>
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
  padding: 1vh 3vw;
  font-weight: 800;
  text-transform: uppercase;
  letter-spacing: 0.06em;
}

.tv-lane { font-size: clamp(14px, min(2.8vw, 4.5vh), 67px); }
.tv-group {
  font-size: clamp(12px, min(1.8vw, 3.1vh), 45px);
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
  overflow: hidden;
}

.tv-side {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 1vh;
  padding: 1.5vh 2vw;
  min-height: 0;
  min-width: 0;
}

.tv-side + .tv-side { border-left: 4px solid #1e293b; }

.tv-name {
  max-width: 100%;
  font-weight: 800;
  text-align: center;
}

/* Names show in full: sized to fit one line, wrapping if they still can't */
.fits {
  line-height: 1.1;
  white-space: normal;
  overflow-wrap: anywhere;
}

.tv-total {
  font-size: clamp(48px, min(19vw, 26vh), 500px);
  font-weight: 900;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}

.tv-throws { display: flex; gap: 1.2vw; }

.tv-throw {
  min-width: 1.4em;
  text-align: center;
  font-size: clamp(18px, min(4.5vw, 6vh), 120px);
  font-weight: 800;
  font-variant-numeric: tabular-nums;
  color: #fbbf24;
}

.tv-throw.empty { color: #334155; }
.tv-throw.drop { color: #f87171; }

/* Winner panel: about 85% of the screen, over the match */
.tv-winner-panel {
  position: absolute;
  inset: 0;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(2, 6, 12, 0.75);
}

.tv-winner-card {
  box-sizing: border-box;
  width: 88vw;
  height: 84vh;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 3vh;
  padding: 4vh 4vw;
  text-align: center;
  background: #022c22;
  border: 6px solid #10b981;
  border-radius: 24px;
  box-shadow: 0 0 80px rgba(16, 185, 129, 0.35);
}

.tv-winner-label {
  font-size: clamp(22px, min(4vw, 7vh), 120px);
  font-weight: 800;
  text-transform: uppercase;
  letter-spacing: 0.2em;
  color: #6ee7b7;
}

.tv-winner-name {
  max-width: 100%;
  font-weight: 900;
  line-height: 1.05;
  color: #f8fafc;
}

.tv-winner-score {
  max-width: 100%;
  font-size: clamp(20px, min(4vw, 7vh), 110px);
  font-weight: 800;
  font-variant-numeric: tabular-nums;
  color: #a7f3d0;
}

.tv-winner-next {
  max-width: 100%;
  font-size: clamp(16px, min(2.6vw, 4vh), 64px);
  font-weight: 700;
  color: #fbbf24;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tv-winner-next .tv-next-label { margin-right: 0.6em; }

/* Notice line: always this tall, empty or not */
.tv-notice {
  flex: none;
  box-sizing: border-box;
  height: clamp(32px, 7vh, 110px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 0 3vw;
  font-weight: 800;
  line-height: 1;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: #fbbf24;
  background: #0f172a;
  white-space: nowrap;
}

/* Round name stacked over the rounds table */
.tv-status {
  display: flex;
  flex-direction: column;
  align-items: center;
  flex: none;
  gap: 0.8vh;
  padding: 0.5vh 2vw 1.2vh;
  font-size: clamp(12px, min(1.8vw, 2.7vh), 45px);
  font-weight: 700;
}

.tv-round { color: #cbd5e1; text-transform: uppercase; letter-spacing: 0.06em; }
.tv-winner { color: #34d399; text-transform: uppercase; }

/* The scoring screen's results table, sized for the TV */
.tv-rounds {
  max-width: 100%;
  border-collapse: collapse;
  font-size: clamp(11px, min(1.55vw, 2.1vh), 38px);
  font-variant-numeric: tabular-nums;
}

.tv-rounds .round-head {
  padding: 0.25em 1.2em;
  text-align: center;
  font-weight: 700;
  color: #a78bfa;
  border-bottom: 2px solid #8b5cf6;
  white-space: nowrap;
}

.tv-rounds .round-head.current { color: #f8fafc; }
.tv-rounds .corner { border-bottom: 2px solid #8b5cf6; }

.tv-rounds .player-head {
  padding: 0.25em 0.8em;
  text-align: left;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: #e2e8f0;
  white-space: normal;
  overflow-wrap: anywhere;
}

.tv-rounds td {
  padding: 0.25em 1.2em;
  text-align: center;
  font-weight: 700;
  color: #cbd5e1;
  border-bottom: 1px solid #1e293b;
}

.tv-rounds td.winner { color: #6ee7b7; background: #064e3b; }
.tv-rounds td.pending { color: #475569; }

.tv-idle {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2vh;
}

.tv-idle-lane { font-size: clamp(36px, min(10vw, 16vh), 260px); font-weight: 900; }
.tv-idle-note {
  font-size: clamp(20px, min(4vw, 6vh), 100px);
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.1em;
  color: #94a3b8;
}

/* One line: round name, then who is next. Next shrinks (ellipsis), the line never wraps */
.tv-status-line {
  display: flex;
  align-items: baseline;
  justify-content: center;
  gap: 1.5vw;
  max-width: 100%;
  min-width: 0;
  font-size: clamp(12px, min(1.8vw, 2.7vh), 45px);
  font-weight: 700;
  line-height: 1.2;
  white-space: nowrap;
}

.tv-status-line > .tv-round,
.tv-status-line > .tv-winner { flex: none; }

.tv-sep { flex: none; color: #475569; }

.tv-next {
  display: flex;
  align-items: baseline;
  gap: 1vw;
  min-width: 0;
}

.tv-next-label {
  flex: none;
  color: #cbd5e1;
  text-transform: uppercase;
  letter-spacing: 0.06em;
}

.tv-next-match {
  min-width: 0;
  color: #fbbf24;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}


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
  z-index: 3;
  right: 2vw;
  bottom: 2vh;
  padding: 0.4em 0.8em;
  font-size: clamp(14px, 1.6vw, 36px);
  background: #7f1d1d;
  color: #fecaca;
  border-radius: 8px;
}
</style>
