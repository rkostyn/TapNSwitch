import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

const read = (path: string) => readFileSync(fileURLToPath(new URL(path, import.meta.url)), 'utf8')

describe('dev server proxy', () => {
  it('forwards every API path the app calls', () => {
    const api = read('../api.ts')
    const config = read('../../vite.config.ts')
    const called = new Set(
      [...api.matchAll(/http\.(?:get|post|put|patch|delete)\(\s*[`'"](\/[a-z]+)/g)].map(m => m[1]),
    )
    // The TV stream URL is built separately
    called.add('/tv')
    const proxied = new Set([...config.matchAll(/'(\/[a-z]+)':\s*\{\s*target/g)].map(m => m[1]))
    expect(called.size).toBeGreaterThan(5)
    expect([...called].filter(prefix => !proxied.has(prefix))).toEqual([])
  })
})
