import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ApiEvent, ApiMatch, SwissStanding } from '../../api'
import { GHOST_PLAYER_ID } from '../../ghost'

const getEvent = vi.fn<(eventId: string) => Promise<ApiEvent>>()
const getMatchesByEvent = vi.fn<(eventId: string) => Promise<ApiMatch[]>>()
const pairNextSwissRound = vi.fn<(eventId: string, force?: boolean) => Promise<ApiMatch[]>>()
vi.mock('../../api', async importOriginal => ({
  ...(await importOriginal<typeof import('../../api')>()),
  getEvent: (id: string) => getEvent(id),
  getMatchesByEvent: (id: string) => getMatchesByEvent(id),
  pairNextSwissRound: (id: string, force?: boolean) => pairNextSwissRound(id, force),
  // Event Detail shows the live standings, not the event's stored copy
  getStandings: async () => [standing],
}))

const { default: EventDetail } = await import('../EventDetail.vue')

const standing: SwissStanding = {
  player: 'p1', match_wins: 2, points: 40, rounds_won: 5, rounds_lost: 1, highest_round: 15,
  matches_played: 2, strength_of_schedule: 1.5, opponents_rounds_won: 3,
}

function event(ruleset: string): ApiEvent {
  return {
    event_id: 'e1', event_name: 'Thursday', event_type: 'tournament', ruleset, is_finished: false,
    roster: [{ player_id: 'p1', name: 'Ann', status: 'active' }],
    swiss_generated_at: '2026-12-01T00:00:00Z', swiss_standings: [standing], standings_generated_at: '2026-12-01T00:00:00Z',
  } as unknown as ApiEvent
}

async function standingsTable(ruleset: string) {
  getEvent.mockResolvedValue(event(ruleset))
  getMatchesByEvent.mockResolvedValue([])
  const wrapper = mount(EventDetail, { props: { eventId: 'e1' } })
  await flushPromises()
  const table = wrapper.get('table.standings-table')
  const result = {
    headers: table.findAll('th').map(c => c.text()),
    row: table.findAll('tbody td').map(c => c.text()),
  }
  wrapper.unmount()
  return result
}

describe('EventDetail standings', () => {
  afterEach(() => {
    vi.resetAllMocks()
    vi.unstubAllGlobals()
  })

  it('shows the Urban columns for an Urban Event', async () => {
    expect(await standingsTable('urban')).toEqual({
      headers: ['#', 'Player', 'Wins', 'Rounds Won', 'Opp. Rounds Won', 'Rounds Lost'],
      row: ['1', 'Ann', '2', '5', '3', '1'],
    })
  })

  it('keeps the IATF columns for an IATF Event', async () => {
    expect(await standingsTable('iatf')).toEqual({
      headers: ['#', 'Player', 'Wins', 'Rounds Won', 'Best Round', 'Points', 'SoS'],
      row: ['1', 'Ann', '2', '5', '15', '40', '1.5'],
    })
  })

  it('pairs the next Swiss Round from Pair Swiss Round 2, asking first when a Match is still open', async () => {
    const confirm = vi.fn(() => true)
    vi.stubGlobal('confirm', confirm)
    getEvent.mockResolvedValue({
      ...event('iatf'),
      swiss_round: 1,
      swiss_matches_per_player: 2,
      swiss_standings: null,
      standings_generated_at: null,
    })
    getMatchesByEvent.mockResolvedValue([
      {
        match_id: 'm1', event_id: 'e1', player_1_id: 'p1', player_2_id: GHOST_PLAYER_ID,
        sequence: 1, match_type: 'swiss', rounds_per_match: 2, swiss_round: 1,
        bracket_round: null, bracket_slot: null, winner_id: null, timestamp: '2026-12-01T00:00:00Z',
        is_locked: false, locked_by: null, is_finished: false,
      },
    ])
    pairNextSwissRound.mockResolvedValue([])
    const wrapper = mount(EventDetail, { props: { eventId: 'e1' } })
    await flushPromises()

    expect(wrapper.text()).toContain('Swiss Round 1 of 2')
    const pairButton = wrapper.findAll('button').find(b => b.text() === 'Pair Swiss Round 2')
    expect(pairButton).toBeDefined()
    await pairButton!.trigger('click')
    await flushPromises()

    expect(confirm).toHaveBeenCalledOnce()
    expect(confirm.mock.calls[0]).toEqual([
      "1 Match in Swiss Round 1 isn't finished. Pair Swiss Round 2 anyway? Open Matches can still be played and count once finished.",
    ])
    expect(pairNextSwissRound).toHaveBeenCalledWith('e1', true)
    wrapper.unmount()
  })
})
