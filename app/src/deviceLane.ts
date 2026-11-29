// The lane this device scores, chosen on the scoreboard. A tournament match
// dealt onto a lane uses that lane instead. Kept per device in localStorage.

import { ref, watch } from 'vue'

const KEY = 'tapnswitch.lane'

function read(): string | null {
  try {
    return localStorage.getItem(KEY) || null
  } catch {
    return null
  }
}

export const deviceLane = ref<string | null>(read())

watch(deviceLane, lane => {
  try {
    if (lane) localStorage.setItem(KEY, lane)
    else localStorage.removeItem(KEY)
  } catch {
    // Private mode: the choice lasts until the page reloads
  }
})
