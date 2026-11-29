<script setup lang="ts">
  // The scoreboard's lane strip: which lane this device scores (its TV shows
  // this match) and who is up next on that lane.
  import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
  import { getLaneState, isSignedIn, type LaneMatch } from '../api'
  import { deviceLane } from '../deviceLane'
  import { laneLabel, venue } from '../venue'

  const props = defineProps<{
    /** The lane in use: a tournament match's own lane, else this device's lane */
    lane: string | null
    /** Set when the match was dealt onto a lane, which then cannot be changed here */
    fixedLane: string | null
    /** Changes whenever the match on the scoreboard changes */
    matchId: string
  }>()

  const REFRESH_MS = 15_000

  const next = ref<LaneMatch | null>(null)
  let timer: ReturnType<typeof setInterval> | null = null

  const laneOptions = computed(() =>
    venue.arenas.flatMap(arena => arena.lanes.map(lane => ({ id: lane.lane_id, label: `${arena.name} · ${lane.label}` }))),
  )

  async function refresh() {
    const lane = props.lane
    if (!lane || !isSignedIn()) {
      next.value = null
      return
    }
    try {
      const state = await getLaneState(lane)
      // Ignore an answer for a lane we have since moved off
      if (props.lane === lane) next.value = state.next
    } catch (e) {
      console.warn(`Could not load what is next on lane ${lane}`, e)
    }
  }

  function onPick(event: Event) {
    deviceLane.value = (event.target as HTMLSelectElement).value || null
  }

  watch(() => [props.lane, props.matchId], refresh)
  onMounted(() => {
    void refresh()
    timer = setInterval(refresh, REFRESH_MS)
  })
  onUnmounted(() => {
    if (timer) clearInterval(timer)
  })
</script>

<template>
  <span class="lane-next">
    <span v-if="fixedLane" class="lane-fixed">{{ laneLabel(fixedLane) }}</span>
    <select
      v-else
      class="lane-select"
      aria-label="Lane this device scores"
      :value="deviceLane ?? ''"
      @change="onPick"
    >
      <option value="">No lane (no TV)</option>
      <option v-for="option in laneOptions" :key="option.id" :value="option.id">{{ option.label }}</option>
    </select>
    <span v-if="next" class="next-up">Next: {{ next.player1 }} vs {{ next.player2 }}</span>
  </span>
</template>

<style scoped>
.lane-next {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.lane-fixed {
  font-size: 0.8rem;
  font-weight: bold;
  text-transform: uppercase;
  letter-spacing: 1px;
  color: #60a5fa;
}

.lane-select {
  min-height: var(--touch-min);
  padding: 4px 8px;
  font-size: 0.8rem;
  background: var(--color-bg-input, #1e293b);
  color: #60a5fa;
  border: 1px solid #334155;
  border-radius: 6px;
}

.next-up {
  font-size: 0.8rem;
  font-weight: bold;
  color: #fbbf24;
}
</style>
