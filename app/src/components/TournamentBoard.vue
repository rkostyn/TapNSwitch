<script setup lang="ts">
  // A tournament's public board (/#/board/{event id}): what is on each lane,
  // who is on deck, and the standings. Large type so it can go on a TV.
  import { computed, onMounted, onUnmounted, ref } from 'vue'
  import { errorStatus, getEventBoard, type BoardBracketMatch, type EventBoard, type LaneMatch } from '../api'
  import { standingsColumns } from '../standingsColumns'

  const props = defineProps<{ eventId: string }>()

  const REFRESH_MS = 5000

  const board = ref<EventBoard | null>(null)
  const problem = ref<'unknown' | 'offline' | null>(null)
  // The Event's Ruleset order, after # and Thrower
  const columns = computed(() => standingsColumns(board.value?.ruleset))
  let timer: ReturnType<typeof setInterval> | null = null

  async function load() {
    try {
      board.value = await getEventBoard(props.eventId)
      problem.value = null
    } catch (e) {
      problem.value = errorStatus(e) === 404 ? 'unknown' : 'offline'
    }
  }

  // Bracket columns, first round to final, once there is a bracket
  const bracketRounds = computed(() => {
    const byRound = new Map<number, BoardBracketMatch[]>()
    for (const match of board.value?.bracket ?? []) {
      byRound.set(match.round, [...(byRound.get(match.round) ?? []), match])
    }
    return [...byRound.entries()]
      .sort(([a], [b]) => a - b)
      .map(([round, matches]) => ({
        round,
        title: matches.length === 1 ? 'Final Match' : matches.length === 2 ? 'Semifinals' : matches.length === 4 ? 'Quarterfinals' : `Round ${round}`,
        matches: [...matches].sort((a, b) => a.slot - b.slot),
      }))
  })

  const label = (match: LaneMatch | null) => (match ? `${match.player1} vs ${match.player2}` : '—')

  onMounted(() => {
    void load()
    timer = setInterval(load, REFRESH_MS)
  })
  onUnmounted(() => {
    if (timer) clearInterval(timer)
  })
</script>

<template>
  <div class="board">
    <p v-if="problem === 'unknown'" class="board-message">Unknown event link</p>
    <template v-else-if="board">
      <header class="board-header">
        <h1>{{ board.event_name || 'Tournament' }}</h1>
        <span v-if="board.is_finished" class="board-closed">Closed</span>
        <span v-if="problem === 'offline'" class="board-offline">Reconnecting…</span>
      </header>

      <div class="board-body">
        <section class="board-lanes" aria-label="Lanes">
          <p v-if="!board.lanes.length" class="board-note">No lanes assigned yet.</p>
          <article v-for="lane in board.lanes" :key="lane.lane_id" class="lane-card">
            <div class="lane-name" :style="{ background: lane.arena_color, color: lane.arena_text_color }">
              {{ lane.lane_label }}
            </div>
            <div class="lane-row">
              <span class="lane-tag">Now</span>
              <span class="lane-match" :class="{ empty: !lane.now }">{{ label(lane.now) }}</span>
            </div>
            <div class="lane-row">
              <span class="lane-tag deck">On deck</span>
              <span class="lane-match" :class="{ empty: !lane.on_deck }">{{ label(lane.on_deck) }}</span>
            </div>
          </article>
        </section>

        <!-- Once the bracket is generated it takes the standings' place -->
        <section v-if="bracketRounds.length" class="board-bracket" aria-label="Bracket">
          <h2>Bracket</h2>
          <div class="bracket-cols">
            <div v-for="col in bracketRounds" :key="col.round" class="bracket-col">
              <h3>{{ col.title }}</h3>
              <div class="bracket-col-matches">
                <article
                  v-for="match in col.matches"
                  :key="match.match_id"
                  class="bracket-card"
                  :class="{ done: match.is_finished, live: match.is_locked && !match.is_finished }"
                >
                  <div class="bracket-name" :class="{ won: match.winner && match.winner === match.player1, tbd: match.player1 === 'TBD' }">{{ match.player1 }}</div>
                  <div class="bracket-name" :class="{ won: match.winner && match.winner === match.player2, tbd: match.player2 === 'TBD' }">{{ match.player2 }}</div>
                  <div class="bracket-info">
                    <span v-if="match.lane_label">{{ match.lane_label }}</span>
                    <span v-if="match.is_finished" class="bracket-state done">Completed</span>
                    <span v-else-if="match.is_locked" class="bracket-state live">Now</span>
                  </div>
                </article>
              </div>
            </div>
          </div>
        </section>
        <section v-else class="board-standings" aria-label="Standings">
          <h2>
            Standings <small v-if="!board.standings_final">live</small>
            <small v-if="board.bracket_size" class="cut-note">top {{ board.bracket_size }} to the bracket</small>
          </h2>
          <table>
            <thead>
              <tr>
                <th>#</th><th>Thrower</th>
                <th v-for="column in columns" :key="column.label" :title="column.title">{{ column.boardLabel }}</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="(row, i) in board.standings"
                :key="row.player"
                :class="{ 'cut-line': board.bracket_size != null && i === board.bracket_size - 1 }"
              >
                <td>{{ i + 1 }}</td>
                <td class="standing-name">{{ row.name }}</td>
                <td v-for="column in columns" :key="column.label">{{ column.value(row) }}</td>
              </tr>
            </tbody>
          </table>
        </section>
      </div>
    </template>
    <p v-else class="board-message">{{ problem === 'offline' ? 'Connecting…' : 'Loading…' }}</p>
  </div>
</template>

<style scoped>
.board {
  position: fixed;
  inset: 0;
  display: flex;
  flex-direction: column;
  gap: 2vh;
  padding: 2vh 2vw;
  background: #05070b;
  color: #f8fafc;
  font-family: system-ui, -apple-system, 'Segoe UI', sans-serif;
  overflow-y: auto;
}

.board-header { display: flex; align-items: center; gap: 2vw; }
.board-header h1 { font-size: clamp(24px, 3.6vw, 90px); font-weight: 900; }
.board-closed, .board-offline {
  padding: 0.3em 0.8em;
  font-size: clamp(14px, 1.4vw, 32px);
  font-weight: 700;
  border-radius: 999px;
  background: #1e293b;
  color: #94a3b8;
}
.board-offline { background: #7f1d1d; color: #fecaca; }

/* One column: the lanes top to bottom, then the standings */
.board-body {
  display: flex;
  flex-direction: column;
  gap: 3vh;
}

/* A column per lane; more lanes than fit wrap onto another line of columns */
.board-lanes {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr));
  gap: 1vw;
  align-items: start;
}

/* Name on top, then now, then on deck */
.lane-card {
  display: flex;
  flex-direction: column;
  min-width: 0;
  background: #0f172a;
  border-radius: 12px;
  overflow: hidden;
}

.lane-card .lane-row {
  flex-direction: column;
  align-items: flex-start;
  gap: 0.2em;
}

.lane-card .lane-tag { width: auto; }

.lane-card .lane-match {
  max-width: 100%;
  white-space: normal;
  overflow-wrap: anywhere;
}

.lane-name {
  padding: 0.4em 0.8em;
  font-size: clamp(18px, 2vw, 48px);
  font-weight: 800;
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.lane-row {
  display: flex;
  align-items: baseline;
  gap: 0.6em;
  padding: 0.5em 0.8em;
  font-size: clamp(18px, 2vw, 48px);
}

.lane-tag {
  flex-shrink: 0;
  width: 4.5em;
  font-size: 0.6em;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: #34d399;
}

.lane-tag.deck { color: #fbbf24; }
.lane-match { font-weight: 800; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lane-match.empty { color: #475569; font-weight: 600; }

.board-bracket h2 {
  margin-bottom: 1vh;
  font-size: clamp(20px, 2.4vw, 60px);
  font-weight: 800;
}

.bracket-cols {
  display: flex;
  gap: 1.5vw;
  overflow-x: auto;
  padding-bottom: 1vh;
}

.bracket-col {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 200px;
}

.bracket-col h3 {
  margin-bottom: 1vh;
  text-align: center;
  font-size: clamp(14px, 1.4vw, 32px);
  font-weight: 800;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: #a78bfa;
}

.bracket-col-matches {
  display: flex;
  flex-direction: column;
  justify-content: space-around;
  gap: 1vh;
  flex: 1;
}

.bracket-card {
  padding: 0.5em 0.7em;
  background: #0f172a;
  border: 2px solid #1e293b;
  border-radius: 10px;
  font-size: clamp(14px, 1.5vw, 36px);
}

.bracket-card.done { border-color: #059669; background: #022c22; }
.bracket-card.live { border-color: #fbbf24; }

.bracket-name {
  padding: 0.15em 0;
  font-weight: 800;
  overflow-wrap: anywhere;
}

.bracket-name.won { color: #34d399; }
.bracket-name.tbd { color: #475569; font-weight: 600; font-style: italic; }

.bracket-info {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 0.4em;
  margin-top: 0.3em;
  font-size: 0.7em;
  font-weight: 700;
  color: #fbbf24;
}

.bracket-state.done { color: #34d399; }

.board-standings h2 {
  margin-bottom: 1vh;
  font-size: clamp(20px, 2.4vw, 60px);
  font-weight: 800;
}

.board-standings h2 small { font-size: 0.5em; color: #94a3b8; text-transform: uppercase; letter-spacing: 0.1em; }

.board-standings table {
  width: 100%;
  border-collapse: collapse;
  font-size: clamp(16px, 1.8vw, 44px);
  font-variant-numeric: tabular-nums;
}

.board-standings th {
  text-align: left;
  padding: 0.3em 0.4em;
  font-size: 0.65em;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: #94a3b8;
  border-bottom: 2px solid #334155;
}

.board-standings td { padding: 0.35em 0.4em; border-bottom: 1px solid #1e293b; font-weight: 700; }
.board-standings tr.cut-line td { border-bottom: 3px dashed #34d399; }
.board-standings h2 .cut-note { margin-left: 0.6em; color: #34d399; }
.board-standings tbody tr:first-child td { color: #34d399; }
.standing-name { max-width: 0; width: 60%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.board-note, .board-message { color: #94a3b8; font-size: clamp(18px, 2vw, 48px); }
.board-message { margin: auto; font-weight: 800; }
</style>
