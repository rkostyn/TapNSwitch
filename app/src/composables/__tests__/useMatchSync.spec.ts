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

  it('saves Tie Breaker Throws into their attempt, never as a Round', async () => {
    const sync = useMatchSync(() => ctx)
    sync.matchId.value = ctx.matchId

    sync.saveTiebreakThrow({ value: 5 }, 1, 1)
    sync.saveTiebreakThrow({ value: 3 }, 2, 1)
    await flushPromises()

    expect(fakeScoringApi.rounds).toEqual([])
    expect(fakeScoringApi.tieBreaker(ctx.matchId)[0]!.throws.map(t => t.points)).toEqual([5, 3])
  })

  it('still delivers a Tie Breaker Throw left waiting by an older version of the app', async () => {
    // Before Tie Breaker saves had their own kind they were submits with roundSeq 0
    localStorage.setItem('tapnswitch.outbox', JSON.stringify([{
      kind: 'submit', matchId: ctx.matchId, throwId: 'old-tb', roundSeq: 0, tieBreakerAttempt: 1,
      player1Id: 'p1', player2Id: '__ghost__', playerId: 'p1', eventId: 'event-1', points: 5, clutch: false, drop: false,
    }]))
    throwOutbox.reload()

    throwOutbox.resume()
    await flushPromises()

    expect(fakeScoringApi.rounds).toEqual([])
    expect(fakeScoringApi.tieBreaker(ctx.matchId)[0]!.throws.map(t => t.throw_id)).toEqual(['old-tb'])
  })

  it.each([
    ['opening it', async (sync: ReturnType<typeof useMatchSync>) => {
      fakeScoringApi.refuseNext('getMatch', 404, 'Match not found')
      await sync.load(ctx, () => 1)
    }],
    ['finishing it', async (sync: ReturnType<typeof useMatchSync>) => {
      fakeScoringApi.refuseNext('finishMatch', 404, 'Match not found')
      expect(await sync.finish()).toBe(false)
    }],
  ])('says the Match was deleted when %s finds it gone', async (_name, act) => {
    const sync = useMatchSync(() => ctx)
    sync.matchId.value = ctx.matchId

    await act(sync)

    expect(sync.gone.value).toBe(true)
    expect(sync.syncError.value).toContain('was deleted')
  })

  it('offers another try, not "deleted", when the Match only failed to load', async () => {
    const sync = useMatchSync(() => ctx)
    fakeScoringApi.failNext('getMatch')

    await sync.load(ctx, () => 1)

    expect([sync.loadFailed.value, sync.gone.value]).toEqual([true, false])
  })
})
