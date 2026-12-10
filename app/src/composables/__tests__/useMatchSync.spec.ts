import { flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fakeScoringApi } from '../../__tests__/fakeScoringApi'
import { eventMatch } from '../../__tests__/scoringFixtures'

vi.mock('../../api', async () => (await import('../../__tests__/fakeScoringApi')).fakeApiModule())
vi.mock('../../matchLock', () => ({ releaseMatch: vi.fn() }))

const { useMatchSync } = await import('../useMatchSync')
const { throwOutbox } = await import('../../throwOutbox')

const ctx = eventMatch({ player2Id: '__ghost__' })

describe('useMatchSync', () => {
  beforeEach(() => {
    fakeScoringApi.reset()
    localStorage.clear()
    throwOutbox.reload()
  })

  it('creates a Round once when the Player and the Ghost save into it at the same time', async () => {
    const sync = useMatchSync(() => ctx)
    sync.matchId.value = ctx.matchId

    sync.saveThrow({ value: 3 }, 1, undefined, 1)
    sync.saveThrow({ value: 0 }, 2, undefined, 1)
    await flushPromises()

    expect(fakeScoringApi.rounds).toHaveLength(1)
    expect(fakeScoringApi.throws.map(t => t.round_id)).toEqual([fakeScoringApi.rounds[0]!.round_id, fakeScoringApi.rounds[0]!.round_id])
    expect(sync.syncError.value).toBe('')
  })

  it('makes no twin Round when a Round create lands but its answer is lost', async () => {
    const sync = useMatchSync(() => ctx)
    sync.matchId.value = ctx.matchId
    fakeScoringApi.loseNextResponse('startRound')

    sync.saveThrow({ value: 3 }, 1, undefined, 1)
    await flushPromises()
    throwOutbox.resume()
    await flushPromises()

    expect(fakeScoringApi.rounds).toHaveLength(1)
    expect(fakeScoringApi.throws).toHaveLength(1)
  })
})
