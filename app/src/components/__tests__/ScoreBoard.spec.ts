import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fakeScoringApi } from '../../__tests__/fakeScoringApi'
import { buttonWithText, mountScoreBoard, roundTotals, tap, throwRound, unmountScoreBoards } from './scoreBoardHarness'
import type { VueWrapper } from '@vue/test-utils'
import { flushPromises } from '@vue/test-utils'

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

  describe('the Tie Breaker', () => {
    const tieBreakerHint = (board: VueWrapper) => board.find('.tiebreak-hint').text()

    /** A one-Round Match thrown level, its Tie Breaker started. */
    async function levelMatchInTieBreaker() {
      const board = await mountScoreBoard({ totalRounds: 1 })
      await throwRound(board, ['Ana', [1, 1, 1, 1, 1]], ['Ben', [1, 1, 1, 1, 1]])
      await buttonWithText(board, 'Start Tie Breaker')!.trigger('click')
      await flushPromises()
      return board
    }

    async function bothMissAClutch(board: VueWrapper) {
      for (const player of ['Ana', 'Ben']) {
        await tap(board, player, 'Clutch')
        await tap(board, player, 'clutch Score 0')
      }
    }

    it('saves each attempt on the Match, not as a Round', async () => {
      const board = await levelMatchInTieBreaker()

      await tap(board, 'Ana', 'Score 5')
      await tap(board, 'Ben', 'Score 5')

      expect(fakeScoringApi.rounds.map(r => r.sequence)).toEqual([1])
      expect(fakeScoringApi.tieBreaker('match-1')).toEqual([
        { phase: 'bull', throws: [expect.objectContaining({ player_id: 'p1', points: 5 }), expect.objectContaining({ player_id: 'p2', points: 5 })] },
      ])
      expect(tieBreakerHint(board)).toContain('Sudden death — Clutch')
    })

    it('is restored mid-way on a second Client: its phase and missed clutch attempts carry on', async () => {
      const first = await levelMatchInTieBreaker()
      await tap(first, 'Ana', 'Score 5')
      await tap(first, 'Ben', 'Score 5')
      await bothMissAClutch(first)
      await bothMissAClutch(first)

      const second = await mountScoreBoard({ totalRounds: 1 })

      expect(buttonWithText(second, 'Start Tie Breaker')).toBeUndefined()
      expect(tieBreakerHint(second)).toContain('Sudden death — Clutch')
      // The third miss in a row goes back to bulls: the two before the reload still count
      await bothMissAClutch(second)
      expect(tieBreakerHint(second)).toContain('Sudden death — Bulls')
      expect(fakeScoringApi.tieBreaker('match-1').map(a => a.phase)).toEqual(['bull', 'clutch', 'clutch', 'clutch'])
    })
  })
})
