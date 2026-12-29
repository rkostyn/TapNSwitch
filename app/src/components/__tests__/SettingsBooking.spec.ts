// Settings says which stored booking credential can't be read, and lets the Venue put it right.
import axios, { type AxiosResponse, type InternalAxiosRequestConfig } from 'axios'
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const CHECKFRONT = {
  system: 'checkfront', system_name: 'Checkfront', supported: true, configured: true,
  api_url: 'https://venue.checkfront.com/api/3.0', has_api_key: true, has_secret: true, has_webhook_key: true,
  player_field_keys: '', unreadable: false, unreadable_credentials: [] as string[], webhook_path: '/webhook/u1',
}

let booking: Record<string, unknown>
let sent: Record<string, unknown>[]

// Set before '../../api' makes its axios instance, which copies the defaults
axios.defaults.adapter = async (config: InternalAxiosRequestConfig) => {
  const answers: Record<string, unknown> = {
    '/account': { user_id: 'u1', user_name: 'durham', venue_name: '', tv_idle_minutes: 60, default_ruleset: 'iatf' },
    '/floor': { owner: 'u1', arenas: [], venue_name: 'durham' },
    '/account/booking': booking,
  }
  let data = answers[config.url ?? '']
  if (config.method === 'put') {
    sent.push(JSON.parse(config.data))
    data = { ...CHECKFRONT, webhook_key: 'fresh-key' }
  }
  const response: AxiosResponse = { status: 200, data, statusText: '', headers: {}, config }
  return response
}
const { default: SettingsModal } = await import('../SettingsModal.vue')

async function openSettings(unreadable: string[]) {
  booking = {
    ...CHECKFRONT,
    configured: !unreadable.some(name => name !== 'webhook_key'),
    has_api_key: !unreadable.includes('api_key'),
    has_secret: !unreadable.includes('api_secret'),
    has_webhook_key: !unreadable.includes('webhook_key'),
    unreadable: unreadable.length > 0,
    unreadable_credentials: unreadable,
  }
  const wrapper = mount(SettingsModal, { global: { stubs: { teleport: true } } })
  await flushPromises()
  return wrapper
}

beforeEach(() => { sent = [] })
afterEach(() => { vi.restoreAllMocks() })

describe('unreadable booking credentials', () => {
  it.each([
    [[], []],
    [['api_key'], ["The stored API key can't be read any more. Enter it again."]],
    [['api_key', 'api_secret'], ["The stored API key and API secret can't be read any more. Enter them again."]],
    [['webhook_key'], [expect.stringContaining("The stored webhook key can't be read any more")]],
    [['api_secret', 'webhook_key'], [
      "The stored API secret can't be read any more. Enter it again.",
      expect.stringContaining('Tap New Webhook Key'),
    ]],
  ])('%j', async (unreadable, warnings) => {
    const wrapper = await openSettings(unreadable)
    expect(wrapper.findAll('.warn').map(warning => warning.text())).toEqual(warnings)
    wrapper.unmount()
  })

  it('makes a new webhook key in place of one that is unreadable', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    const wrapper = await openSettings(['webhook_key'])
    const button = wrapper.findAll('button').find(b => b.text() === 'New Webhook Key')!
    expect(button.attributes('disabled')).toBeUndefined()
    await button.trigger('click')
    await flushPromises()
    expect(sent).toMatchObject([{ system_name: 'Checkfront', new_webhook_key: true }])
    expect(wrapper.get('.webhook-key').text()).toContain('fresh-key')
    expect(wrapper.findAll('.warn')).toEqual([])
    wrapper.unmount()
  })
})
