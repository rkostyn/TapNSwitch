// Throwers are identified by id in matches, throws, late flags and standings;
// these turn an id back into what to show.

import type { RosterPlayer } from './api'
import { GHOST_DISPLAY_NAME, GHOST_PLAYER_ID } from './ghost'

/** The name for a player id. An id missing from the roster is shown as it is. */
export function displayPlayer(id: string | null | undefined, roster: RosterPlayer[] = []): string {
  if (!id) return 'TBD'
  if (id === GHOST_PLAYER_ID) return GHOST_DISPLAY_NAME
  return roster.find(player => player.player_id === id)?.name ?? id
}

/** The throwers to list for an event: everyone not removed. */
export function listedPlayers(roster: RosterPlayer[] = []): RosterPlayer[] {
  return roster.filter(player => player.status !== 'removed')
}
