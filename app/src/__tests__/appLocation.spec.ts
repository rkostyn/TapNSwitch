import { describe, expect, it } from 'vitest'
import { parseAppLocation } from '../appLocation'

const ID = '3f2b6c1e-8a4d-4f5e-9b7a-1c2d3e4f5a6b'

describe('app location in the URL', () => {
  it('reads an event or a match', () => {
    expect(parseAppLocation(`#/event/${ID}`)).toEqual({ kind: 'event', eventId: ID })
    expect(parseAppLocation(`#/match/${ID}`)).toEqual({ kind: 'match', matchId: ID })
  })

  it('ignores anything else, including display links', () => {
    expect(parseAppLocation('')).toBeNull()
    expect(parseAppLocation(`#/tv/${ID}`)).toBeNull()
    expect(parseAppLocation('#/event/nope')).toBeNull()
  })
})
