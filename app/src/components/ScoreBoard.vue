<script setup lang="ts">
  import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue'
  import ScorePad from './ScorePad.vue'
  import type { MatchContext } from '../match'
  import { RULESETS, clutchScoresText, roundTotal, rulesetTag, type PlayerSide, type Ruleset, type ScorePayload } from '../scoring/rules'
  import { useMatchSync } from '../composables/useMatchSync'
  import { DOUBLE_TAP_MS, useMatchScoring } from '../composables/useMatchScoring'
  import { useTvPublisher } from '../composables/useTvPublisher'
  import { useLaneNext } from '../composables/useLaneNext'

  const props = defineProps<{
    player1Name: string
    player2Name: string
    totalRounds: number
    matchContext: MatchContext | null
    /** The Match's Ruleset: which buttons the pads show */
    ruleset: Ruleset
  }>()
  const emit = defineEmits<{
    requestConfig: []
    matchDone: []
  }>()

  const sync = useMatchSync(() => props.matchContext)
  const { syncError, finishing, loadFailed, gone, unsavedCount, isUnsaved, finished, reopening } = sync
  const scoring = useMatchScoring(props, sync)
  const {
    currentRound,
    viewedRound,
    tiebreak,
    displayRound,
    displayScores1,
    displayScores2,
    sidesSwapped,
    slotCount,
    showTiebreak,
    tiebreakInProgress,
    roundComplete,
    player1Disabled,
    player2Disabled,
    gameOver,
    allRoundRows,
    needsTiebreak,
    gameWinner,
    tieUnresolved,
    padDisabled,
    clutchAvailable,
    score,
    startTiebreak,
    nextRound,
    viewRound,
    selectScore,
    confirmReset,
    isSelected,
    ghostSide,
    selected,
    shownThrows,
    nextThrower,
    reset,
  } = scoring

  // The match goes to this lane's TV; the strip shows who is next on it
  const { lane } = useTvPublisher(props, scoring, sync)
  // Who is up next on this lane: shown in place of "Match in Progress" / "Waiting for …"
  const nextUp = useLaneNext(lane, sync.matchId)

  // Scroll container for the score lines — kept pinned to the bottom as tie-break
  // attempts pile up past the visible five slots
  const rowsEl = ref<HTMLElement | null>(null)

  // As sudden death adds slots, keep the newest attempt in view at the bottom
  watch(slotCount, () => {
    if (!showTiebreak.value) return
    nextTick(() => {
      if (rowsEl.value) rowsEl.value.scrollTop = rowsEl.value.scrollHeight
    })
  })

  // Which player name/scores/pad state is on the left vs right panel for the displayed round
  const leftPlayer = computed<PlayerSide>(() => (sidesSwapped.value ? 2 : 1))
  const rightPlayer = computed<PlayerSide>(() => (sidesSwapped.value ? 1 : 2))
  const leftName = computed(() => sidesSwapped.value ? props.player2Name : props.player1Name)
  const rightName = computed(() => sidesSwapped.value ? props.player1Name : props.player2Name)
  const leftScores = computed(() => sidesSwapped.value ? displayScores2.value : displayScores1.value)
  const rightScores = computed(() => sidesSwapped.value ? displayScores1.value : displayScores2.value)
  const leftDisabled = computed(() => padDisabled(leftPlayer.value))
  const rightDisabled = computed(() => padDisabled(rightPlayer.value))
  const leftClutchAvailable = computed(() => clutchAvailable(leftPlayer.value))
  const rightClutchAvailable = computed(() => clutchAvailable(rightPlayer.value))

  // Narrow layouts show one player's pad at a time; the scores panel is always
  // visible. It is the pad of a selected score's player, else of whoever throws
  // next; Staff can switch it by hand until the next throw.
  const shownPlayer = ref<PlayerSide>(1)
  let padSwitchedAt = 0
  watch([sync.matchId, displayRound, showTiebreak, shownThrows, selected], () => {
    const selecting = selected.value && selected.value.player !== ghostSide.value
    const player = selecting ? selected.value!.player : nextThrower.value
    if (!player || player === shownPlayer.value) return
    shownPlayer.value = player
    if (!selecting) padSwitchedAt = Date.now()
  }, { immediate: true })

  const isNarrow = () => window.matchMedia?.('(max-width: 1023px)').matches ?? false

  function padScore(player: PlayerSide, payload: ScorePayload) {
    // The second tap of a double tap lands on the pad that has just switched in
    if (isNarrow() && Date.now() - padSwitchedAt < DOUBLE_TAP_MS) return
    score(player, payload)
  }

  const total = roundTotal

  // Only a Ruleset other than IATF gets a tag, so the pad is never a surprise
  const tag = computed(() => rulesetTag(props.ruleset))
  const clutchScores = computed(() => clutchScoresText(props.ruleset))

  function resetGame() {
    void reset()
  }

  defineExpose({ resetGame })

  // Rebuild local scoring state (from the server, for an event match) whenever
  // a match is selected, so previously played rounds can be reviewed and adjusted.
  watch(() => props.matchContext, () => { resetGame() }, { immediate: true })

  async function backToEvent() {
    await sync.leave()
    emit('matchDone')
  }

  async function finishEventMatch() {
    if (tieUnresolved.value) return
    if (await sync.finish()) emit('matchDone')
  }

  // Keyboard scoring: a number key for one of the Ruleset's scores (0, 1, 3 and 5
  // under IATF) records a regular throw for the left player, or the right player
  // when the left side is locked (its turn is up).
  function handleKeydown(e: KeyboardEvent) {
    if (e.repeat || e.metaKey || e.ctrlKey || e.altKey) return
    const el = e.target as HTMLElement | null
    if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)) return
    if (!/^\d$/.test(e.key)) return
    const points = parseInt(e.key)
    if (!RULESETS[props.ruleset].scores.includes(points)) return
    const payload = { points, clutch: false }
    if (!leftDisabled.value) score(leftPlayer.value, payload)
    else if (!rightDisabled.value) score(rightPlayer.value, payload)
    else return
    e.preventDefault()
  }

  onMounted(() => window.addEventListener('keydown', handleKeydown))
  onUnmounted(() => window.removeEventListener('keydown', handleKeydown))
</script>

<template>
  <div class="scoreboard-root">
    <div v-if="syncError" class="round-bar">
      <span class="sync-error">{{ syncError }}</span>
      <button v-if="gone" type="button" class="retry-load-btn" @click="emit('matchDone')">Back to Events</button>
      <button v-else-if="loadFailed" type="button" class="retry-load-btn" @click="resetGame">Try again</button>
    </div>

    <div class="tab-bar">
      <button class="tab-btn" :class="{ active: shownPlayer === leftPlayer }" @click="shownPlayer = leftPlayer">{{ leftName }}</button>
      <button class="tab-btn" :class="{ active: shownPlayer === rightPlayer }" @click="shownPlayer = rightPlayer">{{ rightName }}</button>
    </div>

    <div class="app-layout">
      <div class="tab-panel panel-p1" :class="{ active: shownPlayer === leftPlayer }">
        <ScorePad :playerName="leftName" :ruleset="ruleset" :disabled="leftDisabled" :clutchAvailable="leftClutchAvailable" @score="padScore(leftPlayer, $event)" />
      </div>

      <div class="tab-panel panel-scores">
      <div class="scoreboard">
        <span class="round-label scoreboard-round">
          {{ showTiebreak ? 'Tie Breaker' : `Round ${displayRound} of ${totalRounds}` }}
          <span v-if="tag" class="ruleset-tag">{{ tag }}</span>
        </span>

        <div class="scoreboard-grid">
          <!-- Player names stay pinned above the (scrollable) score rows -->
          <div class="scoreboard-row scoreboard-head">
            <div class="col-header">{{ leftName }}</div>
            <div class="col-header round-col-label">{{ showTiebreak ? '#' : 'Axe' }}</div>
            <div class="col-header">{{ rightName }}</div>
          </div>

          <div ref="rowsEl" class="scoreboard-rows" :class="{ 'tiebreak-scroll': showTiebreak }">
            <div class="scoreboard-row" v-for="i in slotCount" :key="i">
              <!-- Left player cell -->
              <div class="score-cell" :class="{ filled: leftScores[i-1] !== null }">
                <template v-if="leftScores[i-1] !== null">
                  <button
                    type="button"
                    class="score-btn"
                    :class="{ selected: isSelected(sidesSwapped ? 2 : 1, i-1) }"
                    @click="selectScore(sidesSwapped ? 2 : 1, i-1)"
                  >
                    <span v-if="leftScores[i-1]?.drop" class="drop-marker" role="img" aria-label="Drop">D</span><template v-else>{{ leftScores[i-1]?.value }}</template><span
                      v-if="isUnsaved(leftScores[i-1])" class="unsaved-marker" role="img" aria-label="Unsaved" title="Not saved yet"
                    >•</span>
                  </button>
                  <button
                    v-if="!showTiebreak && isSelected(sidesSwapped ? 2 : 1, i-1)"
                    type="button"
                    class="reset-cancel-btn"
                    aria-label="Delete score"
                    @click.stop="confirmReset"
                  ><span class="reset-cancel-icon">✕</span></button>
                </template>
                <template v-else>–</template>
              </div>

              <div class="round-num">{{ i }}</div>

              <!-- Right player cell -->
              <div class="score-cell" :class="{ filled: rightScores[i-1] !== null }">
                <template v-if="rightScores[i-1] !== null">
                  <button
                    type="button"
                    class="score-btn"
                    :class="{ selected: isSelected(sidesSwapped ? 1 : 2, i-1) }"
                    @click="selectScore(sidesSwapped ? 1 : 2, i-1)"
                  >
                    <span v-if="rightScores[i-1]?.drop" class="drop-marker" role="img" aria-label="Drop">D</span><template v-else>{{ rightScores[i-1]?.value }}</template><span
                      v-if="isUnsaved(rightScores[i-1])" class="unsaved-marker" role="img" aria-label="Unsaved" title="Not saved yet"
                    >•</span>
                  </button>
                  <button
                    v-if="!showTiebreak && isSelected(sidesSwapped ? 1 : 2, i-1)"
                    type="button"
                    class="reset-cancel-btn"
                    aria-label="Delete score"
                    @click.stop="confirmReset"
                  ><span class="reset-cancel-icon">✕</span></button>
                </template>
                <template v-else>–</template>
              </div>
            </div>
          </div>

          <!-- Total stays pinned below the score rows -->
          <div class="scoreboard-row scoreboard-total">
            <div class="total-cell">{{ total(leftScores) }}</div>
            <div class="total-label">Total</div>
            <div class="total-cell">{{ total(rightScores) }}</div>
          </div>
        </div>

        <div class="scoreboard-status-slot">
          <button v-if="viewedRound" class="editing-banner" @click="viewRound(currentRound)">
            Editing Round {{ viewedRound }} — tap to return to Round {{ currentRound }}
          </button>
          <span v-else-if="tiebreakInProgress" class="tiebreak-hint">
            <strong>Sudden death — {{ tiebreak?.phase === 'clutch' ? 'Clutch' : 'Bulls' }}.</strong>
            <template v-if="tiebreak?.phase === 'bull'"> One throw each; both stick a bull ({{ RULESETS[ruleset].bull }}) to force clutch.</template>
            <template v-else> Tap Clutch, then score {{ clutchScores }}. Three misses each drops back to bulls.</template>
          </span>
          <button v-else-if="needsTiebreak && !tiebreak" class="next-round-btn" @click="startTiebreak">
            Drawn — Start Tie Breaker
          </button>
          <button v-else-if="roundComplete && !gameOver && !finished" class="next-round-btn" @click="nextRound">
            Round {{ currentRound }} complete — Start Round {{ currentRound + 1 }}
          </button>
          <!-- An event match ends here too, in the Next Round button's place (hidden while drawn: the tie breaker comes first).
               It waits for every score to be saved. -->
          <button
            v-else-if="gameOver && matchContext && !finished && !tieUnresolved"
            class="next-round-btn"
            :disabled="finishing || unsavedCount > 0"
            @click="finishEventMatch"
          >{{ unsavedCount > 0 ? 'Saving scores…' : finishing ? 'Finishing…' : gameWinner ? `${gameWinner} wins — Finish Match` : 'Finish Match — Drawn' }}</button>
          <button v-else-if="gameOver && !matchContext && !tieUnresolved" class="new-game-btn" @click="emit('requestConfig')">
            {{ gameWinner ? `${gameWinner} wins — New Game` : 'New Game' }}
          </button>
          <!-- Who is up next on this lane when there is someone; otherwise whose throw it is -->
          <span v-else-if="!finished && !gameOver && !roundComplete" class="match-in-progress" :class="{ 'next-up': nextUp }">
            <template v-if="nextUp">Next: {{ nextUp.player1 }} vs {{ nextUp.player2 }}</template>
            <template v-else-if="player1Disabled">Waiting for {{ player2Name }}</template>
            <template v-else-if="player2Disabled">Waiting for {{ player1Name }}</template>
            <template v-else>Match in Progress</template>
          </span>
        </div>
      </div>
      </div>

      <div class="tab-panel panel-p2" :class="{ active: shownPlayer === rightPlayer }">
        <ScorePad :playerName="rightName" :ruleset="ruleset" :mirrored="true" :disabled="rightDisabled" :clutchAvailable="rightClutchAvailable" @score="padScore(rightPlayer, $event)" />
      </div>
    </div>

    <div class="results-section">
      <!-- Leaving lets the Match go: a score still unsaved then could no longer be saved -->
      <div v-if="finished" class="finished-actions">
        <button class="new-game-btn" :disabled="unsavedCount > 0" @click="backToEvent">
          {{ unsavedCount > 0 ? 'Saving scores…' : 'Done Editing — Back to Event' }}
        </button>
        <button class="reopen-btn" :disabled="reopening || unsavedCount > 0" @click="sync.reopen()">
          {{ reopening ? 'Reopening…' : 'Reopen Match' }}
        </button>
      </div>
      <div class="results-table-wrap">
        <table class="results-table">
          <thead>
            <tr>
              <th class="corner"></th>
              <th
                v-for="r in allRoundRows"
                :key="r.round"
                class="round-head"
                :class="{ selectable: r.round <= currentRound, viewing: r.round === displayRound && viewedRound }"
                @click="viewRound(r.round)"
              >Round {{ r.round }}</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <th class="player-head">{{ player1Name }}</th>
              <td
                v-for="r in allRoundRows"
                :key="r.round"
                :class="{ winner: r.status === 'p1', selectable: r.round <= currentRound, viewing: r.round === displayRound && viewedRound }"
                @click="viewRound(r.round)"
              >{{ r.t1 !== null ? r.t1 : '–' }}</td>
            </tr>
            <tr>
              <th class="player-head">{{ player2Name }}</th>
              <td
                v-for="r in allRoundRows"
                :key="r.round"
                :class="{ winner: r.status === 'p2', selectable: r.round <= currentRound, viewing: r.round === displayRound && viewedRound }"
                @click="viewRound(r.round)"
              >{{ r.t2 !== null ? r.t2 : '–' }}</td>
            </tr>
          </tbody>
        </table>
      </div>

    </div>
  </div>
</template>

<style scoped>
.scoreboard-root {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.round-bar {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
}

.round-label {
  font-size: 1.2rem;
  font-weight: bold;
  letter-spacing: 1px;
  color: #a78bfa;
}

.scoreboard-round {
  margin-bottom: 40px;
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.ruleset-tag {
  font-size: 0.7rem;
  font-weight: bold;
  letter-spacing: 1px;
  text-transform: uppercase;
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid #a78bfa;
  color: #c4b5fd;
}

/* Fixed-height slot keeps the panel height constant whether the status shows
   the "Match in Progress" text, the editing button, or nothing at all — so the
   score pads don't shift when it changes. */
.scoreboard-status-slot {
  margin-top: 40px;
  margin-bottom: 20px;
  min-height: 76px;
  min-width: 0;
  max-width: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  text-align: center;
}


.scoreboard-status-slot .match-in-progress.next-up {
  color: #fbbf24;
  overflow-wrap: anywhere;
}

.match-in-progress {
  padding: 0;
}

.lane-banner {
  font-size: 0.8rem;
  font-weight: bold;
  text-transform: uppercase;
  letter-spacing: 1px;
  color: #60a5fa;
}

.sync-error {
  font-size: 0.85rem;
  font-weight: bold;
  color: #fca5a5;
  background: #3b1212;
  padding: 4px 12px;
  border-radius: 8px;
}

.retry-load-btn {
  font-size: 0.95rem;
  font-weight: bold;
  color: #e2e8f0;
  background: #1e293b;
  border: 1px solid #475569;
  border-radius: 8px;
  padding: 10px 20px;
  min-height: 44px;
  cursor: pointer;
}

.editing-banner {
  font-size: 0.85rem;
  font-weight: bold;
  color: #fbbf24;
  background: #3b2800;
  border: 1px solid #eab308;
  padding: 6px 14px;
  border-radius: 8px;
  cursor: pointer;
}

.results-table .selectable {
  cursor: pointer;
}

.results-table .selectable:hover {
  background: #1e293b;
}

.results-table .viewing {
  outline: 2px solid #eab308;
  outline-offset: -2px;
}

.app-layout {
  display: flex;
  flex-direction: row;
  align-items: center;
  justify-content: center;
  gap: 20px;
}

.tab-bar {
  display: none;
}

.tab-btn {
  flex: 1;
  padding: 10px;
  background: none;
  border: none;
  border-bottom: 2px solid transparent;
  color: #64748b;
  font-size: 0.85rem;
  font-weight: bold;
  text-transform: uppercase;
  letter-spacing: 1px;
  cursor: pointer;
  margin-bottom: -2px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tab-btn.active {
  color: #a78bfa;
  border-bottom-color: #a78bfa;
}

.tab-panel {
  flex: 1;
}

.panel-scores {
  flex: 0 0 425px;
  width: 425px;
}

/* iPads are the primary target: portrait iPads (and phones) get the tabbed
   layout; landscape iPads and desktops get the three-column layout. */
@media (max-width: 1023px) {
  .tab-bar {
    display: flex;
    border-bottom: 2px solid #334155;
  }

  .app-layout {
    flex-direction: column;
    align-items: center;
  }

  .tab-panel {
    display: none;
    width: 100%;
    flex: none;
  }

  .tab-panel.active {
    display: flex;
    justify-content: center;
  }

  /* Both pads sit above the scores, so switching Player doesn't move them */
  .panel-p2 {
    order: -1;
  }

  .panel-scores {
    display: flex;
    width: 100%;
    flex-direction: column;
    align-items: center;
  }
}

.scoreboard {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 24px 16px;
  box-sizing: border-box;
}

.scoreboard-grid {
  display: flex;
  flex-direction: column;
  gap: 5px;
  width: 100%;
}

/* Header, each score line, and the total share one column template so their
   columns line up even though they're separate rows (the score lines scroll
   between the pinned header and total). Fixed middle column keeps the three
   aligned regardless of their differing middle content (Axe / # / Total). */
.scoreboard-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 48px minmax(0, 1fr);
  gap: 20px;
  align-items: center;
  width: 100%;
}

.scoreboard-rows {
  display: flex;
  flex-direction: column;
  gap: 5px;
  width: 100%;
}

/* Tie breaker: cap the scrollable score lines at five rows (5 × 44px + 4 × 5px
   gap) so a sixth-plus sudden-death attempt scrolls without moving the pinned
   header/total or nudging the score pads. */
.scoreboard-rows.tiebreak-scroll {
  max-height: calc(5 * var(--touch-min) + 20px);
  overflow-y: auto;
}

.col-header {
  font-size: 1.1rem;
  font-weight: bold;
  text-transform: uppercase;
  letter-spacing: 1px;
  color: #e2e8f0;
  text-align: center;
  padding-bottom: 4px;
  border-bottom: 1px solid #334155;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.round-col-label {
  color: #475569;
  font-size: 1.1rem;
}

.score-cell {
  text-align: center;
  font-size: 1.4rem;
  font-weight: bold;
  color: #334155;
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  height: var(--touch-min);
}

.score-cell.filled {
  color: #e2e8f0;
}

.score-btn {
  font-size: 1.4rem;
  font-weight: bold;
  color: #e2e8f0;
  background: none;
  border: none;
  cursor: pointer;
  min-width: var(--touch-min);
  height: var(--touch-min);
  padding: 2px 6px;
  border-radius: 4px;
  line-height: 1;
}

.score-btn:hover {
  background: #1e293b;
}

.score-btn.selected {
  background: #3b2800;
  outline: 2px solid #eab308;
  border-radius: 4px;
}

.score-btn.selected:hover {
  background: #4d3500;
}

/* Beside the score, out of the flow, so selecting a score moves nothing. The
   touch area is larger than the circle that shows. */
.reset-cancel-btn {
  position: absolute;
  left: calc(50% + var(--touch-min) / 2 + 2px);
  top: 0;
  width: var(--touch-min);
  height: var(--touch-min);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 0;
  background: none;
  border: none;
  cursor: pointer;
}

.reset-cancel-icon {
  width: 24px;
  height: 24px;
  font-size: 0.85rem;
  font-weight: bold;
  line-height: 24px;
  text-align: center;
  color: #e2e8f0;
  background: #334155;
  border-radius: 50%;
}

.reset-cancel-btn:hover .reset-cancel-icon {
  background: #475569;
}

/* Red, as on the Lane TV */
.drop-marker {
  font-weight: bold;
  color: #f87171;
}

/* A score the outbox has not delivered to the server yet */
.unsaved-marker {
  font-size: 0.9rem;
  color: #f59e0b;
  vertical-align: super;
  margin-left: 1px;
}

.round-num {
  text-align: center;
  font-size: 0.75rem;
  color: #475569;
}

.total-cell {
  text-align: center;
  font-size: 1.6rem;
  font-weight: bold;
  color: #e2e8f0;
  padding-top: 6px;
  margin-top: 4px;
}

.total-label {
  text-align: center;
  font-size: 0.75rem;
  font-weight: bold;
  text-transform: uppercase;
  color: #8b5cf6;
  border-top: 2px solid #8b5cf6;
  padding-top: 6px;
  margin-top: 4px;
}

.next-round-btn {
  padding: 12px 28px;
  font-size: 1rem;
  font-weight: bold;
  background-color: #059669;
  color: #fff;
  border: none;
  border-radius: 8px;
  cursor: pointer;
}

.next-round-btn:hover {
  background-color: #047857;
}

.match-in-progress {
  display: inline-block;
  padding: 12px 28px;
  font-size: 1rem;
  font-weight: bold;
  color: #475569;
  letter-spacing: 1px;
}

.results-section {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 16px;
}

.results-title {
  font-size: 1.1rem;
  font-weight: bold;
  text-transform: uppercase;
  letter-spacing: 2px;
  color: #a78bfa;
  margin: 0;
}

.results-table-wrap {
  max-width: 100%;
  overflow-x: auto;
}

.results-table {
  border-collapse: collapse;
  font-size: 1.15rem;
}

/* Round-number column headers across the top */
.results-table .round-head {
  padding: 12px 42px;
  text-align: center;
  border-bottom: 2px solid #8b5cf6;
  font-size: 1.25rem;
  color: #a78bfa;
  white-space: nowrap;
}

/* Player-name row headers down the left */
.results-table .player-head {
  padding: 12px 22px;
  text-align: left;
  font-size: 0.98rem;
  text-transform: uppercase;
  letter-spacing: 1px;
  color: #e2e8f0;
  white-space: nowrap;
}

.results-table .corner {
  border-bottom: 2px solid #8b5cf6;
}

.results-table td {
  padding: 12px 32px;
  text-align: center;
  border-bottom: 1px solid #1e293b;
  color: #cbd5e1;
}

.results-table td.winner {
  font-weight: bold;
  color: #6ee7b7;
  background: #064e3b;
}

.overall-winner {
  font-size: 1.6rem;
  font-weight: bold;
  color: #34d399;
  letter-spacing: 2px;
  text-transform: uppercase;
  padding: 12px 24px;
  border: 3px solid #059669;
  border-radius: 12px;
  background: #022c22;
}

.tiebreak-hint {
  margin: 0;
  max-width: 340px;
  font-size: 0.85rem;
  color: #fbbf24;
  text-align: center;
}

.new-game-btn {
  font-size: 0.95rem;
  font-weight: bold;
  letter-spacing: 1px;
  text-transform: uppercase;
  padding: 8px 20px;
  background: #7c3aed;
  color: #fff;
  border: none;
  border-radius: 8px;
  cursor: pointer;
}

.new-game-btn:hover {
  background: #6d28d9;
}

.finished-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 12px;
}

.finished-actions button {
  min-height: var(--touch-min);
}

.reopen-btn {
  font-size: 0.95rem;
  font-weight: bold;
  padding: 8px 20px;
  color: #e2e8f0;
  background: #1e293b;
  border: 1px solid #475569;
  border-radius: 8px;
  cursor: pointer;
}

.reopen-btn:hover {
  background: #334155;
}
</style>
