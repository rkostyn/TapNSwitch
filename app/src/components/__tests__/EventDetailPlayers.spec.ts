import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { AxiosError, AxiosHeaders } from 'axios'
import type { ApiEvent } from '../../api'

const api = vi.hoisted(() => ({
  getEvent: vi.fn(),
  getMatchesByEvent: vi.fn(),
  addPlayer: vi.fn(),
  returnPlayer: vi.fn(),
  playerLeaves: vi.fn(),
}))
vi.mock('../../api', async importOriginal => ({ ...(await importOriginal<typeof import('../../api')>()), ...api }))

const { default: EventDetail } = await import('../EventDetail.vue')

function event(extra: Partial<ApiEvent> = {}): ApiEvent {
  return {
    event_id: 'e1', event_name: 'Thursday', event_type: 'tournament', pairing_style: 'swiss', is_finished: false,
    players: ['Ann'], late_players: [], swiss_standings: null, swiss_generated_at: null,
    roster: [
      { player_id: 'p1', name: 'Ann', status: 'active' },
      { player_id: 'p2', name: 'Ben', status: 'left' },
    ],
    ...extra,
  } as unknown as ApiEvent
}

function refusal(detail: unknown) {
  const config = { headers: new AxiosHeaders() }
  return new AxiosError('refused', undefined, config, null, { status: 409, statusText: '', headers: {}, config, data: { detail } })
}

async function open(loaded: ApiEvent) {
  api.getEvent.mockResolvedValue(loaded)
  const wrapper = mount(EventDetail, { props: { eventId: 'e1' } })
  await flushPromises()
  const button = (text: string) => wrapper.findAll('button').find(b => b.text() === text)
  const edit = (name: string) => wrapper.get(`button[aria-label="Edit ${name}"]`).trigger('click')
  const add = async (name: string) => {
    await wrapper.get('.add-player-row input').setValue(name)
    await button('Add')!.trigger('click')
    await flushPromises()
  }
  return { wrapper, button, edit, add }
}

beforeEach(() => {
  vi.resetAllMocks()
  api.getMatchesByEvent.mockResolvedValue([])
})

describe('EventDetail locked Players', () => {
  it('disables adding, leaving, removing and returning, and says why; Late and rename stay', async () => {
    const { wrapper, button, edit } = await open(event({ players_locked: true, closed_to_new_players: true }))

    expect(wrapper.text()).toContain('until you press Generate Scores')
    expect(wrapper.get('.add-player-row input').attributes('disabled')).toBeDefined()
    await edit('Ann')
    expect(button('Leave Early')!.attributes('disabled')).toBeDefined()
    expect(button('Remove')!.attributes('disabled')).toBeDefined()
    expect(button('Mark Late')!.attributes('disabled')).toBeUndefined()
    expect(wrapper.get('input[aria-label="Player name"]').attributes('disabled')).toBeUndefined()
    await edit('Ben')
    expect(button('Return')!.attributes('disabled')).toBeDefined()
  })

  it('leaves the Players open otherwise', async () => {
    const { wrapper, button, edit } = await open(event())
    expect(wrapper.text()).not.toContain('Players are locked')
    await edit('Ann')
    expect(button('Leave Early')!.attributes('disabled')).toBeUndefined()
  })

  it('shows the lock when another Client threw first', async () => {
    const { wrapper, add } = await open(event())
    api.addPlayer.mockRejectedValue(refusal('Players are locked'))
    api.getEvent.mockResolvedValue(event({ players_locked: true, closed_to_new_players: true }))

    await add('Eve')

    expect(wrapper.get('.modal-error').text()).toBe('Players are locked')
    expect(wrapper.text()).toContain('until you press Generate Scores')
  })
})

describe('EventDetail adding a Removed name', () => {
  const removed = [
    { player_id: 'old1', name: 'Eve', matches_played: 2, match_wins: 1, points: 40 },
    { player_id: 'old2', name: 'Eve', matches_played: 1, match_wins: 0, points: 12 },
  ]

  it('brings back the one Staff pick, told apart by their scores', async () => {
    const { wrapper, add } = await open(event())
    api.addPlayer.mockRejectedValue(refusal({ message: 'Eve was removed', removed, can_add_new: true }))
    api.returnPlayer.mockResolvedValue(event())

    await add('Eve')
    const choices = wrapper.findAll('.removed-choice li')
    expect(choices.map(c => c.text())).toEqual([
      expect.stringContaining('2 matches played, 1 won, 40 points'),
      expect.stringContaining('1 match played, 0 won, 12 points'),
    ])
    await choices[1]!.get('button').trigger('click')
    await flushPromises()

    expect(api.returnPlayer).toHaveBeenCalledWith('e1', 'old2')
    expect(wrapper.find('.removed-choice').exists()).toBe(false)
    expect(wrapper.find('.modal-error').exists()).toBe(false)
  })

  it('adds a new Player when Staff say so', async () => {
    const { wrapper, button, add } = await open(event())
    api.addPlayer.mockRejectedValueOnce(refusal({ message: 'Eve was removed', removed, can_add_new: true }))
    api.addPlayer.mockResolvedValueOnce(event())

    await add('Eve')
    await button('Add a New Player')!.trigger('click')
    await flushPromises()

    expect(api.addPlayer.mock.calls).toEqual([['e1', 'Eve', false], ['e1', 'Eve', true]])
    expect(wrapper.find('.removed-choice').exists()).toBe(false)
  })

  it('offers no new Player once the Tournament is closed to them', async () => {
    const { button, add } = await open(event({ closed_to_new_players: true, standings_generated_at: 'x' }))
    api.addPlayer.mockRejectedValue(refusal({ message: 'Eve was removed', removed, can_add_new: false }))

    await add('Eve')

    expect(button('Bring Back')).toBeDefined()
    expect(button('Add a New Player')).toBeUndefined()
  })
})
