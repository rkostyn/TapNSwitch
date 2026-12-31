import axios from 'axios'
import { config, type PairingStyle } from './config'
import { getCookie, setCookie } from './cookies'
import { getOrCreateClientId } from './clientId'
import type { TvSnapshot } from './tvSnapshot'
import { DEFAULT_RULESET, type Ruleset } from './scoring/rules'

const http = axios.create({ baseURL: config.apiUrl })

const REFRESH_AFTER_MS = 12 * 60 * 60 * 1000

let refreshPromise: Promise<void> | null = null

// Silently swap in a fresh token once the current one is older than 12 hours.
// Uses a bare axios call so it doesn't re-enter this interceptor.
async function refreshToken(token: string, tokenType: string): Promise<void> {
  const { data } = await axios.post(`${config.apiUrl}/auth/refresh`, null, {
    headers: { Authorization: `${tokenType} ${token}` },
  })
  setCookie('access_token', data.access_token, data.expires_in)
  setCookie('token_type', data.token_type, data.expires_in)
  setCookie('token_issued_at', String(Date.now()), data.expires_in)
}

http.interceptors.request.use(async req => {
  // Matches are locked per device, not per user
  req.headers['X-Client-ID'] = getOrCreateClientId()
  let token = getCookie('access_token')
  const tokenType = getCookie('token_type') ?? 'Bearer'
  if (token) {
    const issuedAt = parseInt(getCookie('token_issued_at') ?? '', 10)
    if (!isNaN(issuedAt) && Date.now() - issuedAt > REFRESH_AFTER_MS) {
      refreshPromise ??= refreshToken(token, tokenType).finally(() => { refreshPromise = null })
      // If the refresh fails, continue with the current (still valid) token
      await refreshPromise.catch(e => { console.error('Token refresh failed; using the current token', e) })
      token = getCookie('access_token') ?? token
    }
    req.headers.Authorization = `${getCookie('token_type') ?? tokenType} ${token}`
  }
  return req
})

// An API path the dev proxy (or a reverse proxy) does not forward comes back as
// the app's index.html with a 200. Treat that as the failure it is, so callers
// take their error path instead of reading fields off a string.
http.interceptors.response.use(response => {
  if (typeof response.data === 'string' && /^\s*<(!doctype|html)/i.test(response.data)) {
    throw new Error(`The API did not answer ${response.config.url}; check that the API proxy forwards it`)
  }
  return response
})

// --- Errors -----------------------------------------------------------------

/** HTTP status of a failed request, if the server answered at all. */
export function errorStatus(e: unknown): number | undefined {
  return axios.isAxiosError(e) ? e.response?.status : undefined
}

/**
 * What to log when a form that sent a password or credential fails: the status,
 * never the error itself, which holds the whole request.
 */
export function failureForLog(e: unknown): string {
  if (!axios.isAxiosError(e)) return e instanceof Error ? e.message : 'unknown error'
  return e.response ? `status ${e.response.status}` : 'no answer'
}

/** The FastAPI `detail` field of a failed request (a string, an object, or a validation list). */
export function errorDetail(e: unknown): unknown {
  return axios.isAxiosError(e) ? (e.response?.data as { detail?: unknown } | undefined)?.detail : undefined
}

/**
 * A user-facing message for a failed request: the API's `detail` when it is a
 * string, or its `detail.message`, otherwise `fallback`.
 */
export function apiErrorMessage(e: unknown, fallback: string): string {
  const detail = errorDetail(e)
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object' && 'message' in detail && typeof detail.message === 'string' && detail.message) {
    return detail.message
  }
  return fallback
}

export interface SwissStanding {
  player: string
  /** Match wins (a Ghost Match counts like any other Match, a level Match as half): the first ranking.
   *  Null on standings saved before match records existed. */
  match_wins: number | null
  points: number
  rounds_won: number
  highest_round: number
  matches_played: number
  /** Strength of Schedule: opponents' match wins added up (the last IATF tiebreak); null as above */
  strength_of_schedule: number | null
  /** Rounds the opponent took (a level Round is neither won nor lost): the last Urban tiebreak.
   *  Missing on standings saved before it existed. */
  rounds_lost?: number
  /** Opponents' Rounds Won: the Rounds won by the Player's Pool Play opponents, added up. Missing as above. */
  opponents_rounds_won?: number
}

/** 'standard' (everyday floor group) or 'tournament'. Missing on older events means standard. */
export type EventType = 'standard' | 'tournament'

/** A thrower in an event. The id stays the same when the name changes. */
export interface RosterPlayer {
  player_id: string
  name: string
  status: 'active' | 'left' | 'removed'
}

export interface ApiEvent {
  event_id: string
  event_name: string | null
  event_type?: EventType
  /** Names of the active throwers */
  players: string[]
  roster: RosterPlayer[]
  /** Player ids */
  late_players: string[]
  timestamp: string
  source?: 'manual' | 'checkfront' | 'tripworks' | 'booking'
  booking_system?: string | null
  checkfront_booking_code?: string | null
  /** The Bookings the Event was made from: several when a session's were merged */
  checkfront_booking_ids?: string[]
  /** Set when the Booking was cancelled in Checkfront (Booking cancelled) */
  booking_cancelled_at?: string | null
  start_timestamp?: string | null
  checkfront_qty?: number
  suggested_arena_count?: number
  suggested_arena_ids?: string[]
  arena_ids?: string[]
  pairing_style?: PairingStyle
  swiss_matches_per_player: number
  swiss_rounds_per_match: number
  swiss_generated_at: string | null
  /** Swiss: the round paired most recently (0 for round robin, or before matches) */
  swiss_round?: number
  swiss_standings: SwissStanding[] | null
  standings_generated_at: string | null
  /** Swiss Tournament in Pool Play: nobody can be added, leave early, be removed or be brought back */
  players_locked?: boolean
  /** Swiss Tournament whose Swiss Round 1 has a Throw: nobody new can join, even after Generate Scores */
  closed_to_new_players?: boolean
  bracket_rounds_per_match: number
  /** How many of the top of the standings make the bracket; null: everyone */
  bracket_size?: number | null
  /** A Match level on Rounds goes to a Tie Breaker; off, the higher total wins (missing on older Events: on) */
  tiebreakers?: boolean
  /** A round ends early once the trailing side can't catch up (default off) */
  out_of_reach?: boolean
  /** Every round is played; off, a match ends once someone has won most rounds (default on) */
  play_all_rounds?: boolean
  /** Rounds per quarterfinal, semifinal and final (null: as the rest of the bracket) */
  finals_rounds_per_match?: number | null
  /** How every Match in the Event is scored, fixed at creation (missing on older events: IATF; read with rulesetOrDefault) */
  ruleset?: string | null
  bracket_generated_at: string | null
  is_finished: boolean
}

export interface ApiMatch {
  match_id: string
  event_id: string | null
  player_1_id: string | null
  player_2_id: string | null
  sequence: number
  match_type: 'swiss' | 'bracket'
  rounds_per_match: number
  bracket_round: number | null
  bracket_slot: number | null
  arena_id?: string | null
  /** Swiss round of a swiss-paired match */
  swiss_round?: number | null
  /** The Match's Ruleset; missing (older Matches) means IATF. See `rulesetOrDefault`. */
  ruleset?: string | null
  winner_id: string | null
  timestamp: string
  is_locked: boolean
  locked_by: string | null
  is_finished: boolean
  /** The Tie Breaker's attempts in order; empty (or missing) unless the Match went to one */
  tie_breaker?: ApiTieBreakerAttempt[]
}

/** A Throw in a Tie Breaker attempt; it belongs to no Round. */
export interface ApiTieBreakerThrow {
  throw_id: string
  timestamp: string
  player_id: string
  points: number
  clutch_called: boolean
  is_drop: boolean
}

/** One Throw each in the Tie Breaker, at the bull or at clutch. Not a Round (ADR 0001). */
export interface ApiTieBreakerAttempt {
  phase: 'bull' | 'clutch'
  throws: ApiTieBreakerThrow[]
}

export interface ApiRound {
  round_id: string
  match_id: string
  player_1_id: string
  player_2_id: string
  sequence: number
  timestamp: string
}

/** Body of a 423 from `POST /match/{id}/lock` when another device holds the match. */
export interface MatchLockedDetail {
  message?: string
  locked_by?: string
}

export async function login(username: string, password: string): Promise<{ access_token: string; token_type: string; expires_in: number }> {
  // btoa takes one byte per character, so UTF-8 encode first
  const credentials = btoa(String.fromCharCode(...new TextEncoder().encode(`${username}:${password}`)))
  const { data } = await http.post('/auth/login', { credentials })
  return data
}

/** Create a User from an Invite. */
export async function register(
  body: { username: string; email: string; password: string; invite: string },
): Promise<{ user_id: string; username: string; email: string }> {
  const { data } = await http.post('/auth/register', body)
  return data
}

// --- Events ---------------------------------------------------------------

export interface EventListOptions {
  /** YYYY-MM-DD in venue timezone; omit for today */
  date?: string
  /** Search event name, booking code, or player */
  q?: string
}

function eventListParams(options?: EventListOptions): Record<string, string> {
  const params: Record<string, string> = {}
  if (options?.date) params.date = options.date
  if (options?.q?.trim()) params.q = options.q.trim()
  return params
}

export async function getEvents(options?: EventListOptions): Promise<ApiEvent[]> {
  const { data } = await http.get('/event', { params: eventListParams(options) })
  return data
}

export async function getActiveCheckfrontEvents(options?: EventListOptions): Promise<ApiEvent[]> {
  const { data } = await http.get('/event/checkfront/active', { params: eventListParams(options) })
  return data
}

export interface CheckfrontStatus {
  configured: boolean
  poll_enabled: boolean
  sync_interval_seconds: number
  api_url: string | null
  group_mode: string
}

/** The venue's booking system, including Checkfront and TripWorks. */
export interface BookingStatus {
  configured: boolean
  supported: boolean
  system: string
  system_name: string
  poll_enabled: boolean
  sync_interval_seconds: number
  api_url: string | null
  group_mode: string
}

export function bookingSourceLabel(source?: string | null, systemName?: string | null): string {
  if (systemName) return systemName
  if (source === 'checkfront') return 'Checkfront'
  if (source === 'tripworks') return 'TripWorks'
  if (source === 'booking') return 'Booking'
  return ''
}

export interface CheckfrontSyncResult {
  synced: number
  skipped: number
  failed: number
  events: ApiEvent[]
}

export async function getCheckfrontStatus(): Promise<CheckfrontStatus> {
  const { data } = await http.get('/integrations/checkfront/status')
  return data
}

export async function syncCheckfrontBookings(): Promise<CheckfrontSyncResult> {
  const { data } = await http.post('/integrations/checkfront/sync')
  return data
}

export async function getBookingStatus(): Promise<BookingStatus> {
  const { data } = await http.get('/integrations/booking/status')
  return data
}

export async function syncBookings(): Promise<CheckfrontSyncResult> {
  const { data } = await http.post('/integrations/booking/sync')
  return data
}

export async function getEvent(eventId: string): Promise<ApiEvent> {
  const { data } = await http.get(`/event/${eventId}`)
  return data
}

export interface NewEventOptions {
  eventType?: EventType
  /** How many of the top of the standings go on to the bracket (null: everyone) */
  bracketSize?: number | null
  /** Colors to put the group on now; a taken one refuses the whole request (409) */
  arenaIds?: string[]
  /** A Match level on Rounds goes to a Tie Breaker (default on); off, the higher total wins */
  tiebreakers?: boolean
  /** End a round early once the trailing side can't catch up (default off) */
  outOfReach?: boolean
  /** Play every round (default on); off, stop once someone has won most rounds */
  playAllRounds?: boolean
  /** Rounds per quarterfinal, semifinal and final (null: as the rest of the bracket) */
  finalsRounds?: number | null
  /** Axe rounds in each group match */
  roundsPerMatch?: number
  /** Swiss rounds (Swiss), or matches per thrower */
  swissRounds?: number
  /** How every Match in the Event is scored (default IATF); fixed once the Event is created */
  ruleset?: Ruleset
}

export async function createEvent(name: string, players: string[], options: NewEventOptions = {}): Promise<ApiEvent> {
  const { data } = await http.post('/event', {
    event_name: name,
    players,
    event_type: options.eventType ?? 'standard',
    bracket_size: options.bracketSize ?? null,
    arena_ids: options.arenaIds ?? [],
    tiebreakers: options.tiebreakers ?? true,
    out_of_reach: options.outOfReach ?? false,
    play_all_rounds: options.playAllRounds ?? true,
    finals_rounds_per_match: options.finalsRounds ?? null,
    ruleset: options.ruleset ?? DEFAULT_RULESET,
    ...(options.roundsPerMatch ? { swiss_rounds_per_match: options.roundsPerMatch } : {}),
    ...(options.swissRounds ? { swiss_matches_per_player: options.swissRounds } : {}),
  })
  return data
}

/**
 * Switch an event between standard and tournament. The API resets its
 * pairing style to the new type's default, and answers 409 once the event
 * has generated matches or a bracket.
 */
export async function setEventType(eventId: string, eventType: EventType): Promise<ApiEvent> {
  const { data } = await http.put(`/event/${eventId}/type`, { event_type: eventType })
  return data
}

export interface LaneInfo {
  lane_id: string
  label: string
}

export interface LaneGroup {
  event_id: string
  event_name: string | null
  event_type?: EventType
  players: string[]
  roster: RosterPlayer[]
  source: string
  checkfront_booking_code: string | null
  booking_cancelled_at?: string | null
  start_timestamp: string | null
  checkfront_qty: number
  suggested_arena_count: number
  suggested_arena_ids: string[]
  arena_ids: string[]
}

/** One colored arena of the venue floor and its lanes. */
export interface VenueArena {
  arena_id: string
  name: string
  color: string
  text_color: string
  lanes: LaneInfo[]
}

/** `GET /venue`: the floor layout (unauthenticated). */
export interface VenueLayout {
  venue: string
  arenas: VenueArena[]
}

export async function getVenue(): Promise<VenueLayout> {
  const { data } = await http.get('/venue')
  return data
}

export interface ArenaCard extends VenueArena {
  group: LaneGroup | null
}

export interface LaneBoard {
  venue: string
  arenas: ArenaCard[]
  waiting: LaneGroup[]
}

export async function getLaneBoard(): Promise<LaneBoard> {
  const { data } = await http.get('/lanes')
  return data
}

export async function assignEventArenas(eventId: string, arenaIds: string[]): Promise<ApiEvent> {
  const { data } = await http.put(`/event/${eventId}/arenas`, { arena_ids: arenaIds })
  return data
}

/** Delete an Event with its Matches and their scores. Its Bookings are not imported again. */
export async function deleteEvent(eventId: string): Promise<void> {
  await http.delete(`/event/${eventId}`)
}

export async function finishEvent(eventId: string): Promise<ApiEvent> {
  const { data } = await http.post(`/event/${eventId}/finish`)
  return data
}

/** A Removed Player whose name is being added, with what tells namesakes apart. */
export interface RemovedPlayer {
  player_id: string
  name: string
  matches_played: number
  match_wins: number
  points: number
}

/** What adding a Removed Player's name asks: who to bring back, or whether to add someone new. */
export interface RemovedNameChoice {
  removed: RemovedPlayer[]
  can_add_new: boolean
}

/** The choice the API asks for (409) when a name being added is a Removed Player's; else null. */
export function removedNameChoice(e: unknown): RemovedNameChoice | null {
  const detail = errorDetail(e)
  if (errorStatus(e) !== 409 || !detail || typeof detail !== 'object' || !('removed' in detail)) return null
  return detail as RemovedNameChoice
}

/**
 * Add a Player, or bring back one who left early. A Removed Player's name is
 * refused (see `removedNameChoice`) unless `asNew`: Staff said it is someone else.
 */
export async function addPlayer(eventId: string, playerName: string, asNew = false): Promise<ApiEvent> {
  const { data } = await http.post(`/event/${eventId}/player`, { player_name: playerName, as_new: asNew })
  return data
}

const playerPath = (eventId: string, playerId: string) => `/event/${eventId}/player/${encodeURIComponent(playerId)}`

export async function renamePlayer(eventId: string, playerId: string, playerName: string): Promise<ApiEvent> {
  const { data } = await http.patch(playerPath(eventId, playerId), { player_name: playerName })
  return data
}

/** Leave early: keeps their scores in the standings. */
export async function playerLeaves(eventId: string, playerId: string): Promise<ApiEvent> {
  const { data } = await http.post(`${playerPath(eventId, playerId)}/leave`)
  return data
}

/** Bring back a Player who left early or was removed, with their scores. */
export async function returnPlayer(eventId: string, playerId: string): Promise<ApiEvent> {
  const { data } = await http.post(`${playerPath(eventId, playerId)}/return`)
  return data
}

/** Remove completely, including from the standings. */
export async function removePlayer(eventId: string, playerId: string): Promise<ApiEvent> {
  const { data } = await http.delete(playerPath(eventId, playerId))
  return data
}

export async function setPlayerLate(eventId: string, playerId: string, late: boolean): Promise<ApiEvent> {
  const { data } = await http.put(`${playerPath(eventId, playerId)}/late`, { late })
  return data
}

export async function updateSwissConfig(
  eventId: string,
  matchesPerPlayer: number,
  roundsPerMatch: number,
  pairingStyle: PairingStyle,
): Promise<ApiEvent> {
  const { data } = await http.put(`/event/${eventId}/swiss-config`, {
    swiss_matches_per_player: matchesPerPlayer,
    swiss_rounds_per_match: roundsPerMatch,
    pairing_style: pairingStyle,
  })
  return data
}

export async function generateSwissMatches(eventId: string): Promise<ApiMatch[]> {
  const { data } = await http.post(`/event/${eventId}/swiss/generate`)
  return data
}

/**
 * Pair the next Swiss Round from the results so far. Refused (409) while the
 * current Swiss Round has unfinished Matches, unless `force` (Staff confirmed).
 */
export async function pairNextSwissRound(eventId: string, force = false): Promise<ApiMatch[]> {
  const { data } = await http.post(`/event/${eventId}/swiss/next-round`, null, { params: force ? { force: true } : {} })
  return data
}

/** How many Pool Play Matches are unfinished, when the API refused (409) to go ahead because of them; else null. */
export function unfinishedMatches(e: unknown): number | null {
  const detail = errorDetail(e)
  if (errorStatus(e) !== 409 || !detail || typeof detail !== 'object' || !('unfinished' in detail)) return null
  return typeof detail.unfinished === 'number' ? detail.unfinished : null
}

/**
 * Generate Scores. Refused (409, see `unfinishedMatches`) while a Pool Play
 * Match is unfinished, unless `force` (Staff said to go ahead).
 */
export async function generateSwissScores(eventId: string, force = false): Promise<SwissStanding[]> {
  const { data } = await http.post(`/event/${eventId}/swiss/scores`, null, { params: force ? { force: true } : {} })
  return data
}

export async function getStandings(eventId: string): Promise<SwissStanding[]> {
  const { data } = await http.get(`/event/${eventId}/standings`)
  return data
}

/**
 * `players`: the top of the standings that go through (omit: the event's bracket
 * size, else everyone). `finalsRounds`: rounds for the quarterfinals, semifinals
 * and final (omit: the event's setting, else `roundsPerMatch`). Refused as
 * `generateSwissScores` is, unless `force`.
 */
export async function generateBracket(
  eventId: string,
  roundsPerMatch: number,
  players: number | null = null,
  finalsRounds: number | null = null,
  force = false,
): Promise<ApiMatch[]> {
  const { data } = await http.post(`/event/${eventId}/bracket/generate`, {
    rounds_per_match: roundsPerMatch, players, finals_rounds_per_match: finalsRounds,
  }, { params: force ? { force: true } : {} })
  return data
}

export async function getBracket(eventId: string): Promise<ApiMatch[]> {
  const { data } = await http.get(`/event/${eventId}/bracket`)
  return data
}

// --- Matches ----------------------------------------------------------------

export async function getMatch(matchId: string): Promise<ApiMatch> {
  const { data } = await http.get(`/match/${matchId}`)
  return data
}

export async function getMatchesByEvent(eventId: string): Promise<ApiMatch[]> {
  const { data } = await http.get(`/match/event/${eventId}`)
  return data
}

export async function lockMatch(matchId: string, force = false): Promise<ApiMatch> {
  const { data } = await http.post(`/match/${matchId}/lock`, null, { params: force ? { force: true } : {} })
  return data
}

export async function unlockMatch(matchId: string): Promise<ApiMatch> {
  const { data } = await http.post(`/match/${matchId}/unlock`)
  return data
}

export async function finishMatch(matchId: string): Promise<ApiMatch> {
  const { data } = await http.post(`/match/${matchId}/finish`)
  return data
}

export async function reopenMatch(matchId: string): Promise<ApiMatch> {
  const { data } = await http.post(`/match/${matchId}/reopen`)
  return data
}

export async function updateMatchRounds(matchId: string, roundsPerMatch: number): Promise<ApiMatch> {
  const { data } = await http.patch(`/match/${matchId}/rounds`, { rounds_per_match: roundsPerMatch })
  return data
}

// --- Rounds & throws --------------------------------------------------------

/**
 * Create a Round, or get the one already stored for `roundId` or for this
 * Match and sequence: a retry with the same client-minted `roundId` makes no twin.
 */
export async function startRound(matchId: string, player1Id: string, player2Id: string, sequence: number, roundId?: string): Promise<ApiRound> {
  const { data } = await http.post('/round', {
    ...(roundId ? { round_id: roundId } : {}),
    match_id: matchId,
    player_1_id: player1Id,
    player_2_id: player2Id,
    sequence,
  })
  return data
}

export async function getRoundsByMatch(matchId: string): Promise<ApiRound[]> {
  const { data } = await http.get(`/round/match/${matchId}`)
  return data
}

/**
 * Save a Throw in a Round (`roundId`) or in a Tie Breaker attempt
 * (`tieBreakerAttempt`, from 1). A retry with the same client-minted `throwId`
 * stores it once.
 */
export async function submitThrow(input: {
  throwId?: string
  playerId: string
  roundId?: string
  tieBreakerAttempt?: number
  matchId: string
  eventId?: string | null
  points: number
  isDrop?: boolean
  clutchCalled?: boolean
}): Promise<string> {
  const { data } = await http.post('/throw/submit', {
    ...(input.throwId ? { throw_id: input.throwId } : {}),
    player_id: input.playerId,
    ...(input.tieBreakerAttempt ? { tie_breaker_attempt: input.tieBreakerAttempt } : { round_id: input.roundId }),
    match_id: input.matchId,
    event_id: input.eventId ?? null,
    points: input.points,
    is_drop: input.isDrop ?? false,
    clutch_called: input.clutchCalled ?? false,
  })
  return data.throw_id
}

export interface ApiThrow {
  throw_id: string
  timestamp: string
  player_id: string
  round_id: string
  match_id: string
  event_id?: string | null
  points: number
  clutch_called?: boolean | null
  is_drop?: boolean | null
}

export async function getThrows(criteria: { matchId?: string; roundId?: string; eventId?: string }): Promise<ApiThrow[]> {
  const { data } = await http.get('/throw/search', {
    params: {
      match_id: criteria.matchId,
      round_id: criteria.roundId,
      event_id: criteria.eventId,
    },
  })
  return data
}

/** Replace a saved Throw's score in one write; it keeps its id and place. */
export async function editThrow(throwId: string, edit: { points: number; isDrop?: boolean; clutchCalled?: boolean }): Promise<ApiThrow> {
  const { data } = await http.put(`/throw/${throwId}`, {
    points: edit.points,
    is_drop: edit.isDrop ?? false,
    clutch_called: edit.clutchCalled ?? false,
  })
  return data
}

/** Replace the score of a Throw in the Match's latest Tie Breaker attempt; it keeps its id and place. */
export async function editTieBreakerThrow(
  matchId: string, throwId: string, edit: { points: number; isDrop?: boolean; clutchCalled?: boolean },
): Promise<ApiMatch> {
  const { data } = await http.put(`/match/${matchId}/tie-breaker/${throwId}`, {
    points: edit.points,
    is_drop: edit.isDrop ?? false,
    clutch_called: edit.clutchCalled ?? false,
  })
  return data
}

export async function deleteThrow(throwId: string): Promise<void> {
  await http.delete(`/throw/${throwId}`)
}

// --- Lanes, TVs and boards ---------------------------------------------------

/** Signed in on this device (lane publishing and lane state need a token). */
export function isSignedIn(): boolean {
  return !!getCookie('access_token')
}

/** A match as the lane and board views show it: names, not ids. */
export interface LaneMatch {
  match_id: string
  player1: string
  player2: string
  stage: 'swiss' | 'bracket'
  lane_id: string | null
  lane_label: string
}

/** One lane: what is being thrown there and what is next. */
export interface LaneState {
  lane_id: string
  lane_label: string
  arena_name: string
  arena_color: string
  arena_text_color: string
  /** Null when the User has set no Venue name */
  venue: string | null
  group: string | null
  live: TvSnapshot | null
  next: LaneMatch | null
}

export interface BoardLane {
  lane_id: string
  lane_label: string
  arena_color: string
  arena_text_color: string
  now: LaneMatch | null
  on_deck: LaneMatch | null
}

export interface BoardStanding extends SwissStanding {
  name: string
}

/** A bracket match on the board: names, not ids */
export interface BoardBracketMatch extends LaneMatch {
  round: number
  slot: number
  winner: string | null
  is_finished: boolean
  is_locked: boolean
}

export interface EventBoard {
  event_id: string
  event_name: string | null
  event_type: EventType
  /** The Ruleset the standings are ranked by (missing: IATF; read with rulesetOrDefault) */
  ruleset?: string | null
  is_finished: boolean
  lanes: BoardLane[]
  standings: BoardStanding[]
  /** Single elimination, round by round; empty until the bracket is generated */
  bracket?: BoardBracketMatch[]
  /** False while standings are worked out live from the scores so far */
  standings_final: boolean
  /** How many of the top make the bracket; null: everyone */
  bracket_size?: number | null
}

/** Publish the match on a lane of this account's floor, for its TV. */
export async function publishLane(laneId: string, snapshot: TvSnapshot): Promise<void> {
  await http.put(`/tv/lane/${encodeURIComponent(laneId)}`, snapshot)
}

export async function clearLane(laneId: string): Promise<void> {
  await http.delete(`/tv/lane/${encodeURIComponent(laneId)}`)
}

/** A lane of this account's floor: its live match and what is next. */
export async function getLaneState(laneId: string): Promise<LaneState> {
  const { data } = await http.get(`/lanes/${encodeURIComponent(laneId)}/state`)
  return data
}

// --- The signed-in account: settings and floor -----------------------------

export interface AccountSettings {
  user_id: string
  user_name: string
  venue_name: string
  /** A lane TV shows "waiting for match" after this long without a score; 0 = never */
  tv_idle_minutes: number
  is_admin: boolean
  /** Where a new Event and a new Casual Match start; read with rulesetOrDefault */
  default_ruleset?: string | null
}

export interface FloorLane {
  lane_id: string
  label: string
  /** The lane TV's link: /#/tv/{lane_uuid} */
  lane_uuid: string
}

export interface FloorArena {
  arena_id: string
  name: string
  color: string
  text_color: string
  lanes: FloorLane[]
}

export interface Floor {
  venue_name: string | null
  arenas: FloorArena[]
}

export async function getAccount(): Promise<AccountSettings> {
  const { data } = await http.get('/account')
  return data
}

export async function updateAccount(
  changes: { venue_name?: string; tv_idle_minutes?: number; default_ruleset?: Ruleset },
): Promise<AccountSettings> {
  const { data } = await http.put('/account', changes)
  return data
}

export async function getFloor(): Promise<Floor> {
  const { data } = await http.get('/floor')
  return data
}

export async function addArena(name: string, color: string, lanes: number): Promise<Floor> {
  const { data } = await http.post('/floor/arenas', { name, color, lanes })
  return data
}

export async function updateArena(arenaId: string, changes: { name?: string; color?: string }): Promise<Floor> {
  const { data } = await http.patch(`/floor/arenas/${encodeURIComponent(arenaId)}`, changes)
  return data
}

export async function removeArena(arenaId: string): Promise<Floor> {
  const { data } = await http.delete(`/floor/arenas/${encodeURIComponent(arenaId)}`)
  return data
}

export async function addLane(arenaId: string): Promise<Floor> {
  const { data } = await http.post(`/floor/arenas/${encodeURIComponent(arenaId)}/lanes`)
  return data
}

export async function removeLane(laneId: string): Promise<Floor> {
  const { data } = await http.delete(`/floor/lanes/${encodeURIComponent(laneId)}`)
  return data
}

/** A credential the server stores encrypted */
export type StoredCredential = 'api_key' | 'api_secret' | 'webhook_key'

/** The User's Checkfront settings. The API key and secrets are never sent back. */
export interface CheckfrontSettings {
  configured: boolean
  api_url?: string
  has_api_key?: boolean
  has_secret?: boolean
  has_webhook_key?: boolean
  player_field_keys?: string
  /** A stored credential can't be decrypted (the server's key changed) */
  unreadable?: boolean
  /** Which ones: enter the key or secret again, or create a new webhook key */
  unreadable_credentials?: StoredCredential[]
  /** API path of this account's webhook */
  webhook_path: string
  /** Only in the reply that created it: copy it into Checkfront then */
  webhook_key?: string | null
}

/** Change the signed-in account's password; other devices are signed out. Returns a fresh token. */
export async function changePassword(currentPassword: string, newPassword: string): Promise<{ access_token: string; token_type: string; expires_in: number }> {
  const { data } = await http.put('/account/password', { current_password: currentPassword, new_password: newPassword })
  return data
}

export async function getCheckfrontSettings(): Promise<CheckfrontSettings> {
  const { data } = await http.get('/account/checkfront')
  return data
}

export async function saveCheckfrontSettings(settings: {
  api_url: string
  /** A blank key or secret keeps the stored one */
  api_key: string
  api_secret: string
  player_field_keys: string
  new_webhook_key?: boolean
}): Promise<CheckfrontSettings> {
  const { data } = await http.put('/account/checkfront', settings)
  return data
}

export async function clearCheckfrontSettings(): Promise<CheckfrontSettings> {
  const { data } = await http.delete('/account/checkfront')
  return data
}

export async function testCheckfront(): Promise<{ ok: boolean; bookings_today: number }> {
  const { data } = await http.post('/account/checkfront/test')
  return data
}

/** The User's booking system. The API key and secret are never sent back. */
export interface BookingSettings {
  system: string
  system_name: string
  supported: boolean
  configured: boolean
  api_url?: string
  has_api_key?: boolean
  has_secret?: boolean
  has_webhook_key?: boolean
  player_field_keys?: string
  /** As in CheckfrontSettings */
  unreadable?: boolean
  unreadable_credentials?: StoredCredential[]
  webhook_path: string
  webhook_key?: string | null
}

export async function getBookingSettings(): Promise<BookingSettings> {
  const { data } = await http.get('/account/booking')
  return data
}

export async function saveBookingSettings(settings: {
  system_name: string
  api_url: string
  /** A blank key or secret keeps the stored one */
  api_key: string
  api_secret: string
  player_field_keys: string
  new_webhook_key?: boolean
}): Promise<BookingSettings> {
  const { data } = await http.put('/account/booking', settings)
  return data
}

export async function clearBookingSettings(): Promise<BookingSettings> {
  const { data } = await http.delete('/account/booking')
  return data
}

export async function testBooking(): Promise<{ ok: boolean; bookings_today: number }> {
  const { data } = await http.post('/account/booking/test')
  return data
}

/** A new TV link for the lane; the old one stops working. */
export async function regenerateLaneLink(laneId: string): Promise<Floor> {
  const { data } = await http.post(`/floor/lanes/${encodeURIComponent(laneId)}/regenerate`)
  return data
}

/** A lane TV's state by its link (public). */
export async function getTvState(laneUuid: string): Promise<LaneState> {
  const { data } = await http.get(`/tv/${laneUuid}`)
  return data
}

/** The server-sent events URL a lane TV listens on. */
export function tvStreamUrl(laneUuid: string): string {
  return `${config.apiUrl}/tv/${laneUuid}/stream`
}

export async function getEventBoard(eventId: string): Promise<EventBoard> {
  const { data } = await http.get(`/event/${eventId}/board`)
  return data
}
