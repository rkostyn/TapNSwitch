<script setup lang="ts">
  // The scoreboard's lane strip: the lane this match is thrown on (its TV
  // shows the match) and who is up next on that lane. Hidden for a match
  // without a lane.
  import { onMounted, onUnmounted, ref, watch } from 'vue'
  import { getLaneState, isSignedIn, type LaneMatch } from '../api'
  import { laneLabel } from '../venue'

  const props = defineProps<{
    /** The lane the match was dealt onto, e.g. "red-1" */
    lane: string | null
    /** Changes whenever the match on the scoreboard changes */
    matchId: string
  }>()

  const REFRESH_MS = 15_000

  const next = ref<LaneMatch | null>(null)
  let timer: ReturnType<typeof setInterval> | null = null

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
  <span v-if="lane" class="lane-next">
    <span class="lane-fixed">{{ laneLabel(lane) }}</span>
    <!-- Always there, one line: no jump when the next match loads -->
    <span class="next-up" :class="{ none: !next }">Next: {{ next ? `${next.player1} vs ${next.player2}` : '—' }}</span>
  </span>
</template>

<style scoped>
.lane-next {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  max-width: 100%;
  min-width: 0;
  text-align: center;
}

.lane-fixed {
  font-size: 0.8rem;
  font-weight: bold;
  text-transform: uppercase;
  letter-spacing: 1px;
  color: #60a5fa;
}

.next-up {
  display: block;
  max-width: 100%;
  font-size: 0.8rem;
  line-height: 1.25;
  height: 1.25em;
  font-weight: bold;
  color: #fbbf24;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.next-up.none { color: #475569; }
</style>
