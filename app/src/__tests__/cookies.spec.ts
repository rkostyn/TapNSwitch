import { afterEach, describe, expect, it, vi } from 'vitest'
import { deleteCookie, setCookie } from '../cookies'

// The browser never gives a cookie's flags back, so read what was written
function written(protocol: string, write: () => void): string[] {
  const page = { cookie: '' }
  vi.stubGlobal('document', page)
  vi.stubGlobal('location', { protocol })
  write()
  return page.cookie.split('; ')
}

afterEach(() => vi.unstubAllGlobals())

describe('cookies', () => {
  it('are Secure when the app is served over HTTPS', () => {
    const cookie = written('https:', () => setCookie('token', 'a b', 60))
    expect(cookie).toEqual(expect.arrayContaining(['token=a%20b', 'max-age=60', 'SameSite=Strict', 'Secure']))
  })

  it('are not Secure over HTTP, where the browser would drop them', () => {
    expect(written('http:', () => setCookie('token', 'abc', 60))).not.toContain('Secure')
  })

  it('are cleared with the flags they were set with', () => {
    expect(written('https:', () => deleteCookie('token'))).toEqual(expect.arrayContaining(['max-age=0', 'Secure']))
    expect(written('http:', () => deleteCookie('token'))).not.toContain('Secure')
  })
})
