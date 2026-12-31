import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ApiEvent, SwissStanding } from '../../api'

const api = vi.hoisted(() => ({
  getEvent: vi.fn(),
  getMatchesByEvent: vi.fn(),
  getStandings: vi.fn(),
  generateSwissScores: vi.fn(),
  generateBracket: vi.fn(),
}))

vi.mock('../../api', () => ({
  ...api,
  apiErrorMessage: (_e: unknown, fallback: string) => fallback,
  errorStatus: () => undefined,
  unfinishedMatches: (e: unknown) => (e as { unfinished?: number }).unfinished ?? null,
}))

const { useEventDetail } = await import('../useEventDetail')

const standing = (player: string): SwissStanding => ({
  player, match_wins: 0, points: 0, rounds_won: 0, highest_round: 0, matches_played: 1, strength_of_schedule: 0,
} as SwissStanding)

function event(stored: SwissStanding[] | null): ApiEvent {
  return {
    event_id: 'e1', event_name: 'Tourney', roster: [], late_players: [],
    swiss_matches_per_player: 1, swiss_rounds_per_match: 1, swiss_generated_at: '2026-12-01T10:00:00Z',
    swiss_standings: stored, standings_generated_at: stored ? '2026-12-01T11:00:00Z' : null,
  } as unknown as ApiEvent
}

function detail() {
  return useEventDetail(() => 'e1', { onLoaded: () => {}, onMatchSelected: () => {}, onRosterChanged: () => {}, onClosed: () => {}, onDeleted: () => {} })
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

describe('useEventDetail unfinished Pool Play', () => {
  const confirm = vi.fn<(message?: string) => boolean>()
  const steps = [
    ['Generate Scores', api.generateSwissScores, (d: ReturnType<typeof detail>) => d.generateScores()],
    ['the Bracket', api.generateBracket, (d: ReturnType<typeof detail>) => d.confirmBracket()],
  ] as const

  beforeEach(() => {
    vi.resetAllMocks()
    vi.stubGlobal('confirm', confirm)
    api.getEvent.mockResolvedValue(event(null))
    api.getMatchesByEvent.mockResolvedValue([])
  })
  afterEach(() => vi.unstubAllGlobals())

  it.each(steps)('asks before %s, with how many are left, then goes ahead', async (_name, call, press) => {
    call.mockRejectedValueOnce({ unfinished: 3 }).mockResolvedValueOnce([])
    confirm.mockReturnValue(true)
    const d = detail()
    await d.load()

    await press(d)

    expect(confirm.mock.calls[0]![0]).toContain("3 Pool Play Matches aren't finished")
    expect(call.mock.calls.map(args => args[args.length - 1])).toEqual([false, true])
    expect(d.error.value).toBe('')
  })

  it.each(steps)('leaves %s alone when Staff say no', async (_name, call, press) => {
    call.mockRejectedValueOnce({ unfinished: 1 })
    confirm.mockReturnValue(false)
    const d = detail()
    await d.load()

    await press(d)

    expect(confirm.mock.calls[0]![0]).toContain("1 Pool Play Match isn't finished")
    expect(call).toHaveBeenCalledOnce()
    expect(d.error.value).toBe('')
  })

  it.each(steps)('does not ask before %s once Pool Play is finished', async (_name, call, press) => {
    call.mockResolvedValueOnce([])
    const d = detail()
    await d.load()

    await press(d)

    expect(confirm).not.toHaveBeenCalled()
    expect(call).toHaveBeenCalledOnce()
  })
})
