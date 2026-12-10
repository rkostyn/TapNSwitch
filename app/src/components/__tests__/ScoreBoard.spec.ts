import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fakeScoringApi } from '../../__tests__/fakeScoringApi'
import { buttonWithText, mountScoreBoard, roundTotals, tap, throwRound, unmountScoreBoards } from './scoreBoardHarness'

vi.mock('../../api', async () => (await import('../../__tests__/fakeScoringApi')).fakeApiModule())

describe('ScoreBoard', () => {
  beforeEach(() => fakeScoringApi.reset())
  afterEach(() => unmountScoreBoards())

  it('scores a Round from the pads and offers the next Round', async () => {
    const board = await mountScoreBoard()

    await throwRound(board, ['Ana', [5, 3, 3, 1, 0]], ['Ben', [3, 3, 1, 1, 0]])

    expect(roundTotals(board, 'Ana')).toEqual(['12', '–', '–'])
    expect(roundTotals(board, 'Ben')).toEqual(['8', '–', '–'])
    expect(buttonWithText(board, 'Round 1 complete — Start Round 2')).toBeDefined()
    expect(fakeScoringApi.throws.map(t => t.points)).toEqual([5, 3, 3, 3, 3, 1, 1, 1, 0, 0])
  })

  it('takes a called Clutch on a Player’s last axe of the Round', async () => {
    const board = await mountScoreBoard()
    await throwRound(board, ['Ana', [1, 1, 1, 1]], ['Ben', [1, 1, 1, 1]])

    await tap(board, 'Ana', 'Clutch')
    await tap(board, 'Ana', 'clutch Score 7')

    expect(roundTotals(board, 'Ana')[0]).toBe('11')
    expect(fakeScoringApi.throws[fakeScoringApi.throws.length - 1]).toMatchObject({ player_id: 'p1', points: 7, clutch_called: true })
  })
})
