import axios, { AxiosError, type AxiosResponse, type InternalAxiosRequestConfig } from 'axios'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'

// The server's side of each request: what was sent, and what to answer
let sent: { url?: string; body: Record<string, string> }[] = []
let reply: { status: number; data: unknown } | 'offline'

// Set before '../../api' makes its axios instance, which copies the defaults
axios.defaults.adapter = async (config: InternalAxiosRequestConfig) => {
  sent.push({ url: config.url, body: JSON.parse(config.data) })
  if (reply === 'offline') throw new AxiosError('Network Error', 'ERR_NETWORK', config)
  const response: AxiosResponse = { ...reply, statusText: '', headers: {}, config }
  if (reply.status >= 400) throw new AxiosError('refused', 'ERR_BAD_REQUEST', config, null, response)
  return response
}
const { default: InviteView } = await import('../InviteView.vue')
const { login } = await import('../../api')

async function submit() {
  const wrapper = mount(InviteView, { props: { invite: 'aB3_x-Z' } })
  await wrapper.get('#invite-username').setValue('durham')
  await wrapper.get('#invite-email').setValue('durham@example.com')
  await wrapper.get('#invite-password').setValue('longenough123')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  sent = []
  reply = { status: 200, data: { user_id: 'u1', username: 'durham', email: 'durham@example.com' } }
})

describe('InviteView', () => {
  it('creates the User from the Invite, then points to Log In', async () => {
    const wrapper = await submit()

    expect(sent).toEqual([{
      url: '/auth/register',
      body: { username: 'durham', email: 'durham@example.com', password: 'longenough123', invite: 'aB3_x-Z' },
    }])
    expect(wrapper.text()).toContain('durham')
    expect(wrapper.find('form').exists()).toBe(false)
    // Without the hash, so the link loads the scoring app
    expect(wrapper.get('a').attributes('href')).toBe('/')
  })

  it("shows the server's refusal and keeps what was entered", async () => {
    reply = { status: 400, data: { detail: 'This Invite is not valid. Ask for a new Invite.' } }
    const wrapper = await submit()

    expect(wrapper.get('[role="alert"]').text()).toBe('This Invite is not valid. Ask for a new Invite.')
    expect(wrapper.get<HTMLInputElement>('#invite-username').element.value).toBe('durham')
  })

  it('explains details the server rejects, and a server it cannot reach', async () => {
    reply = { status: 422, data: { detail: [{ msg: 'too short' }] } }
    expect((await submit()).get('[role="alert"]').text()).toContain('Check the username')

    reply = 'offline'
    expect((await submit()).get('[role="alert"]').text()).toBe('Could not reach the server.')
  })
})

describe('login', () => {
  it('sends a name and password beyond ASCII as UTF-8, which the server reads', async () => {
    reply = { status: 200, data: { access_token: 't', token_type: 'bearer', expires_in: 1 } }

    await login('Zoë', 'pässwörd–123')

    // "Zoë:pässwörd–123" in UTF-8, base64 encoded
    expect(sent[0]?.body.credentials).toBe('Wm/Dqzpww6Rzc3fDtnJk4oCTMTIz')
  })
})
