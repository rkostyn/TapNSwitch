import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

const getAccount = vi.fn()
let signedIn = true
vi.mock('../api', () => ({ getAccount: () => getAccount(), isSignedIn: () => signedIn }))

// Fresh module (and store) per test
async function load() {
  vi.resetModules()
  return import('../defaultRuleset')
}

describe('default Ruleset', () => {
  beforeEach(() => {
    getAccount.mockReset()
    signedIn = true
    vi.spyOn(console, 'warn').mockImplementation(() => {})
  })

  it('is IATF until the User default loads', async () => {
    const d = await load()
    expect(d.defaultRuleset.value).toBe('iatf')
  })

  it("reads the User's default from the server", async () => {
    getAccount.mockResolvedValue({ default_ruleset: 'urban' })
    const d = await load()
    expect(await d.loadDefaultRuleset()).toBe('urban')
    expect(d.defaultRuleset.value).toBe('urban')
  })

  it('reads a missing or unknown default as IATF', async () => {
    getAccount.mockResolvedValue({ default_ruleset: 'darts' })
    const d = await load()
    expect(await d.loadDefaultRuleset()).toBe('iatf')
    getAccount.mockResolvedValue({})
    expect(await d.loadDefaultRuleset()).toBe('iatf')
  })

  it('keeps the last known default when the server cannot be reached', async () => {
    getAccount.mockResolvedValueOnce({ default_ruleset: 'urban' }).mockRejectedValueOnce(new Error('offline'))
    const d = await load()
    await d.loadDefaultRuleset()
    expect(await d.loadDefaultRuleset()).toBe('urban')
  })

  it('is IATF when signed out', async () => {
    getAccount.mockResolvedValue({ default_ruleset: 'urban' })
    const d = await load()
    await d.loadDefaultRuleset()
    signedIn = false
    expect(await d.loadDefaultRuleset()).toBe('iatf')
  })

  it('shows a saved default straight away', async () => {
    const d = await load()
    d.setDefaultRuleset('urban')
    expect(d.defaultRuleset.value).toBe('urban')
  })

  it('starts a choice on the default and moves it to the server value', async () => {
    getAccount.mockResolvedValue({ default_ruleset: 'urban' })
    const d = await load()
    const choice = ref<'iatf' | 'urban'>('urban')
    const started = d.startOnDefault(choice)
    expect(choice.value).toBe('iatf')
    await started
    expect(choice.value).toBe('urban')
  })

  it('leaves a choice alone once Staff change it', async () => {
    let answer: (value: unknown) => void = () => {}
    getAccount.mockReturnValue(new Promise(resolve => { answer = resolve }))
    const d = await load()
    d.setDefaultRuleset('urban')
    const choice = ref<'iatf' | 'urban'>('iatf')
    const started = d.startOnDefault(choice)
    expect(choice.value).toBe('urban')
    choice.value = 'iatf'
    answer({ default_ruleset: 'urban' })
    await started
    expect(choice.value).toBe('iatf')
  })
})
