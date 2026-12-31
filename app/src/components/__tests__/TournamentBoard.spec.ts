import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { BoardStanding, EventBoard } from '../../api'

const getEventBoard = vi.fn<(eventId: string) => Promise<EventBoard>>()
vi.mock('../../api', () => ({ getEventBoard: (id: string) => getEventBoard(id), errorStatus: () => null }))

const { default: TournamentBoard } = await import('../TournamentBoard.vue')

function row(name: string, values: Partial<BoardStanding>): BoardStanding {
  return {
    player: name.toLowerCase(), name, match_wins: 1, points: 10, rounds_won: 2, rounds_lost: 1,
    highest_round: 5, matches_played: 1, strength_of_schedule: 0.5, opponents_rounds_won: 3, ...values,
  }
}

function board(ruleset: string | undefined, standings: BoardStanding[]): EventBoard {
  return {
    event_id: 'e1', event_name: 'Thursday', event_type: 'tournament', is_finished: false, lanes: [],
    standings, standings_final: true, bracket: [], ruleset,
  }
}

async function standingsTable(data: EventBoard) {
  getEventBoard.mockResolvedValue(data)
  const wrapper = mount(TournamentBoard, { props: { eventId: 'e1' } })
  await flushPromises()
  const table = wrapper.get('section[aria-label="Standings"] table')
  const cells = (selector: string) => table.findAll(selector).map(c => c.text())
  return {
    wrapper,
    headers: cells('th'),
    rows: table.findAll('tbody tr').map(r => r.findAll('td').map(c => c.text())),
  }
}

describe('TournamentBoard standings', () => {
  afterEach(() => getEventBoard.mockReset())

  it('shows the Urban columns for an Urban Event', async () => {
    const { wrapper, headers, rows } = await standingsTable(
      board('urban', [row('Ann', { rounds_won: 4, opponents_rounds_won: 6, rounds_lost: 2 })]),
    )

    expect(headers).toEqual(['#', 'Player', 'W', 'Rds', 'Opp Rds', 'Lost'])
    expect(rows).toEqual([['1', 'Ann', '1', '4', '6', '2']])
    wrapper.unmount()
  })

  it('keeps the IATF columns for an IATF Event, and for one stored without a Ruleset', async () => {
    for (const ruleset of ['iatf', undefined]) {
      const { wrapper, headers, rows } = await standingsTable(
        board(ruleset, [row('Ann', { rounds_won: 4, highest_round: 7, points: 30, strength_of_schedule: 2 })]),
      )

      expect(headers).toEqual(['#', 'Player', 'W', 'Rds', 'Best', 'Pts', 'SoS'])
      expect(rows).toEqual([['1', 'Ann', '1', '4', '7', '30', '2']])
      wrapper.unmount()
    }
  })
})
