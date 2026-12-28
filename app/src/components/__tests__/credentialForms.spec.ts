// A form that sends a password or credential never writes it to the console.
import { inspect } from 'node:util'
import axios, { AxiosError, type AxiosResponse, type InternalAxiosRequestConfig } from 'axios'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const SETTINGS: Record<string, unknown> = {
  '/account': { user_id: 'u1', user_name: 'durham', venue_name: '', tv_idle_minutes: 60, default_ruleset: 'iatf' },
  '/floor': { owner: 'u1', arenas: [], venue_name: 'durham' },
  '/account/booking': { system: '', system_name: '', supported: false, configured: false },
}

// The answer to every request that changes something
let refusal: number | 'offline'

// Set before '../../api' makes its axios instance, which copies the defaults
axios.defaults.adapter = async (config: InternalAxiosRequestConfig) => {
  const response: AxiosResponse = { status: 200, data: SETTINGS[config.url ?? ''], statusText: '', headers: {}, config }
  if (config.method === 'get') return response
  if (refusal === 'offline') throw new AxiosError('Network Error', 'ERR_NETWORK', config)
  throw new AxiosError('refused', 'ERR_BAD_RESPONSE', config, null, { ...response, status: refusal, data: {} })
}
const { default: AppHeader } = await import('../AppHeader.vue')
const { default: InviteView } = await import('../InviteView.vue')
const { default: SettingsModal } = await import('../SettingsModal.vue')

// Dialogs open inside the wrapper, where the test can reach them
const IN_PLACE = { global: { stubs: { teleport: true } } }

let logged: string[]

beforeEach(() => {
  logged = []
  for (const level of ['error', 'warn', 'log'] as const) {
    vi.spyOn(console, level).mockImplementation((...args) => { logged.push(inspect(args, { depth: 10 })) })
  }
})
afterEach(() => { vi.restoreAllMocks() })

const FORMS: { name: string; send: () => Promise<VueWrapper>; secrets: string[] }[] = [
  {
    name: 'creating a User from an Invite',
    secrets: ['longenough123', 'aB3_x-Z'],
    async send() {
      const wrapper = mount(InviteView, { props: { invite: 'aB3_x-Z' } })
      await wrapper.get('#invite-username').setValue('durham')
      await wrapper.get('#invite-email').setValue('durham@example.com')
      await wrapper.get('#invite-password').setValue('longenough123')
      await wrapper.get('form').trigger('submit')
      return wrapper
    },
  },
  {
    name: 'signing in',
    secrets: ['longenough123', btoa('durham:longenough123')],
    async send() {
      const wrapper = mount(AppHeader, IN_PLACE)
      await wrapper.get('.login-btn').trigger('click')
      await wrapper.get('#login-username').setValue('durham')
      await wrapper.get('#login-password').setValue('longenough123')
      await wrapper.get('.modal-submit').trigger('click')
      return wrapper
    },
  },
  {
    name: 'changing the password',
    secrets: ['oldpassword', 'longenough123'],
    async send() {
      const wrapper = mount(SettingsModal, IN_PLACE)
      await flushPromises()
      await wrapper.get('#pw-current').setValue('oldpassword')
      await wrapper.get('#pw-new').setValue('longenough123')
      await wrapper.get('#pw-confirm').setValue('longenough123')
      await wrapper.get('.password-form').trigger('submit')
      return wrapper
    },
  },
  {
    name: 'saving booking credentials',
    secrets: ['the-api-key', 'the-api-secret'],
    async send() {
      const wrapper = mount(SettingsModal, IN_PLACE)
      await flushPromises()
      await wrapper.get('#bk-system').setValue('Checkfront')
      await wrapper.get('#cf-key').setValue('the-api-key')
      await wrapper.get('#cf-secret').setValue('the-api-secret')
      await wrapper.get('.cf-btn.primary').trigger('click')
      return wrapper
    },
  },
]

describe.each(FORMS)('$name', ({ send, secrets }) => {
  it.each([500, 'offline'] as const)('logs only the status when the answer is %s', async answer => {
    refusal = answer
    const wrapper = await send()
    await flushPromises()
    wrapper.unmount()

    const failures = logged.join('\n')
    expect(failures).toContain(answer === 'offline' ? 'no answer' : '500')
    for (const secret of secrets) expect(failures).not.toContain(secret)
  })
})
