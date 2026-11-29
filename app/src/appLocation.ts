// Where the scoring app is (an event's screen, or a match on the scoreboard),
// kept in the URL hash so a refresh comes back to it: /#/event/{id} or
// /#/match/{id}. Written with replaceState, so it adds no history entries.
// /#/tv/... and /#/board/... are display links (see displayRoute.ts).

export type AppLocation =
  | { kind: 'event'; eventId: string }
  | { kind: 'match'; matchId: string }
  | null

const UUID = '[0-9a-fA-F-]{36}'

export function parseAppLocation(hash: string): AppLocation {
  const event = hash.match(new RegExp(`^#/event/(${UUID})/?$`))
  if (event?.[1]) return { kind: 'event', eventId: event[1].toLowerCase() }
  const match = hash.match(new RegExp(`^#/match/(${UUID})/?$`))
  if (match?.[1]) return { kind: 'match', matchId: match[1].toLowerCase() }
  return null
}

export function readAppLocation(): AppLocation {
  return parseAppLocation(location.hash)
}

export function setAppLocation(next: AppLocation): void {
  const hash = !next ? '' : next.kind === 'event' ? `#/event/${next.eventId}` : `#/match/${next.matchId}`
  if (location.hash === hash) return
  history.replaceState(history.state, '', `${location.pathname}${location.search}${hash}`)
}

/** Forget an event location (closing the Events screen), but keep a match one. */
export function leaveEventLocation(): void {
  if (readAppLocation()?.kind === 'event') setAppLocation(null)
}
