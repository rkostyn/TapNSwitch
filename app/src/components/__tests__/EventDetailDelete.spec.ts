import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ApiEvent } from '../../api'
import { getOrCreateClientId } from '../../clientId'
import { AxiosError, AxiosHeaders } from 'axios'

const api = vi.hoisted(() => ({ getEvent: vi.fn(), getMatchesByEvent: vi.fn(), getThrows: vi.fn(), deleteEvent: vi.fn() }))
vi.mock('../../api', async importOriginal => ({ ...(await importOriginal<typeof import('../../api')>()), ...api }))

const { default: EventDetail } = await import('../EventDetail.vue')

const notFound = () => {
  const config = { headers: new AxiosHeaders() }
  return new AxiosError('gone', undefined, config, null, { status: 404, statusText: '', headers: {}, config, data: {} })
}

let wrapper: VueWrapper

async function open(extra: Partial<ApiEvent> = {}) {
  api.getEvent.mockResolvedValue({
    event_id: 'e1', event_name: 'Thursday', is_finished: false, players: [], roster: [], late_players: [],
    swiss_standings: null, swiss_generated_at: null, ...extra,
  })
  wrapper = mount(EventDetail, { props: { eventId: 'e1' }, attachTo: document.body })
  await flushPromises()
}

const popup = () => document.querySelector<HTMLElement>('.delete-modal')
const popupText = () => popup()?.textContent?.replace(/\s+/g, ' ') ?? ''

async function press(text: string, within: ParentNode = document) {
  const button = [...within.querySelectorAll('button')].find(b => b.textContent?.trim() === text)
  if (!button) throw new Error(`No "${text}" button`)
  button.click()
  await flushPromises()
}

beforeEach(() => {
  vi.resetAllMocks()
  api.getMatchesByEvent.mockResolvedValue([])
  api.getThrows.mockResolvedValue([])
})
afterEach(() => wrapper.unmount())

describe('EventDetail Delete', () => {
  it.each([false, true])('asks twice, then deletes and leaves (closed: %s)', async is_finished => {
    await open({ is_finished })
    api.getThrows.mockResolvedValue([{ match_id: 'm1' }, { match_id: 'm1' }, { match_id: 'm2' }])

    await press('Delete Event')
    expect(popupText()).toContain('2 matches with scores in Thursday will be lost for good')
    expect(popupText()).not.toContain('another Client')
    expect(popupText()).not.toContain('imported')
    await press('Continue')
    expect(api.deleteEvent).not.toHaveBeenCalled()
    await press('Delete for Good')

    expect(api.deleteEvent).toHaveBeenCalledExactlyOnceWith('e1')
    expect(wrapper.emitted('deleted')).toEqual([['e1']])
  })

  it('warns when a Match is open on another Client, not on this one', async () => {
    const mine = { match_id: 'm1', is_locked: true, locked_by: getOrCreateClientId() }
    await open()
    api.getMatchesByEvent.mockResolvedValue([mine])
    await press('Delete Event')
    expect(popupText()).not.toContain('another Client')
    await press('Cancel', popup()!)

    api.getMatchesByEvent.mockResolvedValue([mine, { match_id: 'm2', is_locked: true, locked_by: 'other' }])
    await press('Delete Event')
    expect(popupText()).toContain('A match is open on another Client')
    await press('Continue')
    expect(popupText()).toContain('Are you sure?')
  })

  it.each([
    [['1'], "Its booking from Checkfront won't be imported again"],
    [['1', '2'], "Its 2 bookings from Checkfront won't be imported again"],
  ])('says the Bookings %j will not come back', async (checkfront_booking_ids, note) => {
    await open({ source: 'checkfront', checkfront_booking_ids })
    await press('Delete Event')
    expect(popupText()).toContain(note)
  })

  it.each(['losses', 'final'])('closes on ✕ or Cancel but not on a tap outside (%s)', async step => {
    await open()
    for (const way of ['✕', 'Cancel']) {
      await press('Delete Event')
      if (step === 'final') await press('Continue')
      document.querySelector<HTMLElement>('.modal-overlay')!.click()
      await flushPromises()
      expect(popup()).not.toBeNull()
      await press(way, popup()!)
      expect(popup()).toBeNull()
    }
    expect(api.deleteEvent).not.toHaveBeenCalled()
  })

  it('leaves too when the Event was already deleted, and stays when the delete fails', async () => {
    await open()
    api.deleteEvent.mockRejectedValueOnce(new Error('offline'))
    await press('Delete Event')
    await press('Continue')
    await press('Delete for Good')
    expect(wrapper.emitted('deleted')).toBeUndefined()
    expect(wrapper.text()).toContain('Failed to delete the event.')

    api.deleteEvent.mockRejectedValueOnce(notFound())
    await press('Delete Event')
    await press('Continue')
    await press('Delete for Good')
    expect(wrapper.emitted('deleted')).toHaveLength(1)
  })

  it('says so when the Event it opens was deleted', async () => {
    await open()
    wrapper.unmount()
    api.getEvent.mockRejectedValue(notFound())
    wrapper = mount(EventDetail, { props: { eventId: 'e1' } })
    await flushPromises()
    expect(wrapper.text()).toContain('This event no longer exists.')
  })
})
