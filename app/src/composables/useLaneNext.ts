// Who is up next on a lane (GET /lanes/{lane}/state), refreshed every 15 s and
// whenever the lane or the match on the scoreboard changes. Null without a
// lane, when signed out, or when nothing is queued.

import { onMounted, onUnmounted, ref, watch, type Ref } from 'vue'
import { getLaneState, isSignedIn, type LaneMatch } from '../api'

const REFRESH_MS = 15_000

export function useLaneNext(lane: Ref<string | null>, matchId: Ref<string>) {
  const next = ref<LaneMatch | null>(null)
  let timer: ReturnType<typeof setInterval> | null = null

  async function refresh() {
    const asked = lane.value
    if (!asked || !isSignedIn()) {
      next.value = null
      return
    }
    try {
      const state = await getLaneState(asked)
      // Ignore an answer for a lane we have since moved off
      if (lane.value === asked) next.value = state.next
    } catch (e) {
      console.warn(`Could not load what is next on lane ${asked}`, e)
    }
  }

  watch([lane, matchId], refresh)
  onMounted(() => {
    void refresh()
    timer = setInterval(refresh, REFRESH_MS)
  })
  onUnmounted(() => {
    if (timer) clearInterval(timer)
  })

  return next
}
