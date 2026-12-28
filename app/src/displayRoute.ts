// Deep links that open a display, or an Invite, instead of the scoring app. Hash links
// (/#/tv/...) work on any static host; plain paths work where the server
// falls back to index.html.

export type DisplayRoute =
  | { kind: 'app' }
  /** A lane TV, locked to one lane by its UUID */
  | { kind: 'tv'; laneUuid: string }
  /** A tournament's on-deck and standings board */
  | { kind: 'board'; eventId: string }
  /** An Invite: the screen to create a User */
  | { kind: 'invite'; invite: string }

const UUID = '[0-9a-fA-F-]{36}'

export function parseDisplayRoute(hash: string, pathname: string): DisplayRoute {
  const raw = hash.startsWith('#/') ? hash.slice(1) : pathname
  const tv = raw.match(new RegExp(`^/tv/(${UUID})/?$`))
  if (tv?.[1]) return { kind: 'tv', laneUuid: tv[1].toLowerCase() }
  const board = raw.match(new RegExp(`^/board/(${UUID})/?$`))
  if (board?.[1]) return { kind: 'board', eventId: board[1].toLowerCase() }
  // Hash only: a path would put the Invite in server logs
  const invite = hash.match(/^#\/invite\/([^/]+)\/?$/)
  if (invite?.[1]) return { kind: 'invite', invite: invite[1] }
  return { kind: 'app' }
}

export function readDisplayRoute(): DisplayRoute {
  return parseDisplayRoute(location.hash, location.pathname)
}

/** The full link to an event's board, for sharing. */
export function boardUrl(eventId: string): string {
  return `${location.origin}${location.pathname}#/board/${eventId}`
}

/** The full link to a lane's TV, for setting up the TV. */
export function tvUrl(laneUuid: string): string {
  return `${location.origin}${location.pathname}#/tv/${laneUuid}`
}
