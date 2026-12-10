import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ApiEvent, SwissStanding } from '../../api'

const api = vi.hoisted(() => ({
  getEvent: vi.fn(),
  getMatchesByEvent: vi.fn(),
  getStandings: vi.fn(),
  generateSwissScores: vi.fn(),
}))

vi.mock('../../api', () => ({
  ...api,
  apiErrorMessage: (_e: unknown, fallback: string) => fallback,
  errorStatus: () => undefined,
}))

const { useEventDetail } = await import('../useEventDetail')

const standing = (player: string): SwissStanding => ({
  player, match_wins: 0, points: 0, rounds_won: 0, highest_round: 0, matches_played: 1, strength: 0,
} as SwissStanding)

function event(stored: SwissStanding[] | null): ApiEvent {
  return {
    event_id: 'e1', event_name: 'Tourney', roster: [], late_players: [],
    swiss_matches_per_player: 1, swiss_rounds_per_match: 1, swiss_generated_at: '2026-12-01T10:00:00Z',
    swiss_standings: stored, standings_generated_at: stored ? '2026-12-01T11:00:00Z' : null,
  } as unknown as ApiEvent
}

function detail() {
  return useEventDetail(() => 'e1', { onLoaded: () => {}, onMatchSelected: () => {}, onRosterChanged: () => {}, onClosed: () => {} })
}

describe('useEventDetail standings', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.getMatchesByEvent.mockResolvedValue([])
  })

  it('shows the standings as they stand now, not the copy stored by Generate Scores', async () => {
    // Generate Scores stored Alice first; a Throw edited since puts Bob on top
    api.getEvent.mockResolvedValue(event([standing('alice'), standing('bob')]))
    api.getStandings.mockResolvedValue([standing('bob'), standing('alice')])
    const d = detail()

    await d.load()

    expect(d.standings.value?.map(s => s.player)).toEqual(['bob', 'alice'])
  })

  it('shows no standings before Generate Scores', async () => {
    api.getEvent.mockResolvedValue(event(null))
    const d = detail()

    await d.load()

    expect(d.standings.value).toBeNull()
    expect(api.getStandings).not.toHaveBeenCalled()
  })
})
