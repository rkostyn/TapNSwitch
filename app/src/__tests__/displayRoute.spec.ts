import { describe, expect, it } from 'vitest'
import { parseDisplayRoute } from '../displayRoute'

const LANE = '3f2b6c1e-8a4d-4f5e-9b7a-1c2d3e4f5a6b'

describe('display deep links', () => {
  it('opens a lane TV from a hash or path link', () => {
    expect(parseDisplayRoute(`#/tv/${LANE}`, '/')).toEqual({ kind: 'tv', laneUuid: LANE })
    expect(parseDisplayRoute('', `/tv/${LANE}/`)).toEqual({ kind: 'tv', laneUuid: LANE })
  })

  it('opens a tournament board', () => {
    expect(parseDisplayRoute(`#/board/${LANE}`, '/')).toEqual({ kind: 'board', eventId: LANE })
  })

  it('is the scoring app otherwise', () => {
    expect(parseDisplayRoute('', '/')).toEqual({ kind: 'app' })
    expect(parseDisplayRoute('#/tv/red-1', '/')).toEqual({ kind: 'app' })
  })
})
