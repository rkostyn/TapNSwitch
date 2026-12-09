import { describe, expect, it, vi } from 'vitest'
import type { MatchContext } from '../../match'

const startRound = vi.fn()
const submitThrow = vi.fn()
vi.mock('../../api', () => ({
  apiErrorMessage: () => '',
  deleteThrow: vi.fn(),
  finishMatch: vi.fn(),
  getRoundsByMatch: vi.fn(),
  getThrows: vi.fn(),
  startRound: (...args: unknown[]) => startRound(...args),
  submitThrow: (...args: unknown[]) => submitThrow(...args),
}))
vi.mock('../../matchLock', () => ({ releaseMatch: vi.fn() }))

const { useMatchSync } = await import('../useMatchSync')

const ctx = { eventId: 'e', player1Id: 'p1', player2Id: '__ghost__', isFinished: false } as MatchContext

describe('useMatchSync', () => {
  it('creates a Round once when the Player and the Ghost save into it at the same time', async () => {
    startRound.mockImplementation(async () => ({ round_id: 'r1' }))
    submitThrow.mockResolvedValue('t')
    const sync = useMatchSync(() => ctx)

    await Promise.all([
      sync.saveThrow({ value: 3 }, 1, undefined, 1),
      sync.saveThrow({ value: 0 }, 2, undefined, 1),
    ])

    expect(startRound).toHaveBeenCalledTimes(1)
    expect(submitThrow.mock.calls.map(([t]) => t.roundId)).toEqual(['r1', 'r1'])
    expect(sync.syncError.value).toBe('')
  })
})
