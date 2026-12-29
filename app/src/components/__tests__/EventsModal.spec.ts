import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ getEvents: vi.fn(), createEvent: vi.fn(), getLaneBoard: vi.fn(), getAccount: vi.fn() }))
vi.mock('../../api', async importOriginal => ({ ...(await importOriginal<typeof import('../../api')>()), ...api }))

const { default: EventsModal } = await import('../EventsModal.vue')

function button(text: string): HTMLButtonElement {
  const found = [...document.querySelectorAll('button')].find(b => b.textContent?.trim() === text)
  if (!found) throw new Error(`No "${text}" button`)
  return found
}

describe('EventsModal new Event form', () => {
  beforeEach(() => {
    vi.resetAllMocks()
    api.getEvents.mockResolvedValue([])
    api.getLaneBoard.mockResolvedValue({ arenas: [] })
  })
  afterEach(() => { document.body.innerHTML = '' })

  it.each(['Standard group', 'Tournament'])('starts a %s on 3 Rounds a Match and 2 Swiss Rounds', async type => { // glossary-ok: the button's text
    const wrapper = mount(EventsModal, { attachTo: document.body })
    await flushPromises()
    button('+ New Event').click()
    await flushPromises()
    button(type).click()
    for (const [selector, value] of [['input[placeholder="Event name"]', 'Friday'], ['#new-event-player-0', 'Ann'], ['#new-event-player-1', 'Ben']] as const) {
      const input = document.querySelector<HTMLInputElement>(selector)!
      input.value = value
      input.dispatchEvent(new Event('input'))
    }
    await flushPromises()
    button('Create Event').click()
    await flushPromises()

    expect(api.createEvent).toHaveBeenCalledOnce()
    const options = api.createEvent.mock.calls[0]![2]
    expect(options.roundsPerMatch).toBe(3)
    expect(options.swissRounds).toBe(type === 'Tournament' ? 2 : undefined)
    wrapper.unmount()
  })
})

describe('EventsModal after an Event is deleted', () => {
  it('goes back to the Events list, loaded again', async () => {
    vi.resetAllMocks()
    api.getEvents.mockResolvedValue([])
    const detail = { name: 'EventDetail', emits: ['deleted'], template: '<button @click="$emit(\'deleted\', \'e1\')">deleted</button>' }
    const wrapper = mount(EventsModal, { attachTo: document.body, props: { initialEventId: 'e1' }, global: { stubs: { EventDetail: detail } } })
    await flushPromises()

    button('deleted').click()
    await flushPromises()

    expect(document.body.textContent).toContain('No events today.')
    expect(api.getEvents).toHaveBeenCalledTimes(2)
    expect(wrapper.emitted('eventDeleted')).toEqual([['e1']])
    wrapper.unmount()
  })
})
