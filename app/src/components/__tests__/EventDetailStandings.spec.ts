import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ApiEvent, SwissStanding } from '../../api'

const getEvent = vi.fn<(eventId: string) => Promise<ApiEvent>>()
vi.mock('../../api', async importOriginal => ({
  ...(await importOriginal<typeof import('../../api')>()),
  getEvent: (id: string) => getEvent(id),
  getMatchesByEvent: async () => [],
  // Event Detail shows the live standings, not the event's stored copy
  getStandings: async () => [standing],
}))

const { default: EventDetail } = await import('../EventDetail.vue')

const standing: SwissStanding = {
  player: 'p1', match_wins: 2, points: 40, rounds_won: 5, rounds_lost: 1, highest_round: 15,
  matches_played: 2, strength: 1.5, opponents_rounds_won: 3,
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
  afterEach(() => getEvent.mockReset())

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
})
