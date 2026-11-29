// The floor layout (arenas, their colors and lanes). Signed in, it is the
// account's own floor (`GET /floor`); signed out, the default layout
// (`GET /venue`). Until it loads, or if it fails, the label helpers fall back
// to the raw ids.

import { reactive, readonly } from 'vue'
import { getFloor, getVenue, isSignedIn, type VenueArena } from './api'

export type { VenueArena } from './api'

const state = reactive<{ name: string | null; arenas: VenueArena[] }>({
  name: null,
  arenas: [],
})

/** The loaded layout; `arenas` is empty until `loadVenue` succeeds. */
export const venue = readonly(state)

let loading: Promise<void> | null = null

async function fetchLayout(): Promise<{ name: string | null; arenas: VenueArena[] }> {
  if (isSignedIn()) {
    const floor = await getFloor()
    return { name: floor.venue_name, arenas: floor.arenas }
  }
  const layout = await getVenue()
  return { name: layout.venue, arenas: layout.arenas }
}

/** Load the layout once. Never rejects; a failed load can be retried by calling again. */
export function loadVenue(): Promise<void> {
  loading ??= fetchLayout()
    .then(layout => {
      if (!Array.isArray(layout.arenas)) throw new Error('The floor layout has no arenas list')
      state.name = layout.name
      state.arenas = layout.arenas
    })
    .catch(e => {
      console.error('Failed to load the floor layout; arena and lane labels will show raw ids', e)
      loading = null
    })
  return loading
}

/** Load the layout again: after signing in or out, or editing the floor. */
export function reloadVenue(): Promise<void> {
  loading = null
  return loadVenue()
}

/** Show a floor the caller already has (an edit's reply) without another request. */
export function setVenueArenas(arenas: VenueArena[], name?: string | null): void {
  if (!Array.isArray(arenas)) return
  state.arenas = arenas
  if (name !== undefined) state.name = name
}

export function arenaById(arenaId: string): VenueArena | undefined {
  return state.arenas.find(arena => arena.arena_id === arenaId)
}

export function arenaLabel(arenaIds: string[] | null | undefined): string {
  if (!arenaIds?.length) return ''
  return arenaIds.map(id => arenaById(id)?.name ?? id).join(' / ')
}

export function laneLabel(laneId: string | null | undefined): string {
  if (!laneId) return ''
  for (const arena of state.arenas) {
    const lane = arena.lanes.find(l => l.lane_id === laneId)
    if (lane) return `${arena.name} · ${lane.label}`
  }
  return laneId
}
