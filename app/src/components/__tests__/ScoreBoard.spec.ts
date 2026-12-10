import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fakeScoringApi } from '../../__tests__/fakeScoringApi'
import { buttonWithText, mountScoreBoard, roundTotals, tap, throwRound, unmountScoreBoards } from './scoreBoardHarness'

vi.mock('../../api', async () => (await import('../../__tests__/fakeScoringApi')).fakeApiModule())
vi.mock('../../matchLock', () => ({ releaseMatch: vi.fn() }))

const { throwOutbox, RETRY_FIRST_MS } = await import('../../throwOutbox')

describe('ScoreBoard', () => {
  beforeEach(() => {
    fakeScoringApi.reset()
    localStorage.clear()
    throwOutbox.reload()
  })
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

describe('ScoreBoard on venue Wi-Fi', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    fakeScoringApi.reset()
    localStorage.clear()
    throwOutbox.reload()
  })
  afterEach(() => {
    unmountScoreBoards()
    vi.useRealTimers()
  })

  async function retry() {
    await vi.advanceTimersByTimeAsync(RETRY_FIRST_MS * 2)
    await flushPromises()
  }

  const unsavedMarks = (board: Awaited<ReturnType<typeof mountScoreBoard>>) => board.findAll('[aria-label="Unsaved"]')

  it('marks a score whose save failed as unsaved until a retry saves it', async () => {
    const board = await mountScoreBoard()
    // Each new score tries the waiting ones again: both saves fail
    fakeScoringApi.failNext('submitThrow', 2)

    await throwRound(board, ['Ana', [5]], ['Ben', [3]])

    expect(unsavedMarks(board)).toHaveLength(2)
    expect(board.text()).toContain('Scores not saved yet')

    await retry()

    expect(unsavedMarks(board)).toHaveLength(0)
    expect(board.text()).not.toContain('Scores not saved yet')
    expect(fakeScoringApi.throws.map(t => t.points)).toEqual([5, 3])
  })

  it('holds Finish Match until every score is saved', async () => {
    const board = await mountScoreBoard({ totalRounds: 1 })
    await throwRound(board, ['Ana', [5, 3, 3, 1]], ['Ben', [3, 3, 1, 1]])
    fakeScoringApi.failNext('submitThrow', 2)
    await throwRound(board, ['Ana', [0]], ['Ben', [0]])

    const held = buttonWithText(board, 'Saving scores')
    expect(held?.attributes('disabled')).toBeDefined()

    await retry()

    const finish = buttonWithText(board, 'Finish Match')
    expect(finish?.attributes('disabled')).toBeUndefined()
    await finish!.trigger('click')
    await flushPromises()
    expect(fakeScoringApi.finished).toEqual(['match-1'])
  })

  it('shows an error, not a scorable board, when the Match fails to load, and loads it on Try again', async () => {
    const round = fakeScoringApi.seedRound('match-1', 1)
    fakeScoringApi.seedThrow({ player_id: 'p1', round_id: round.round_id, match_id: 'match-1', points: 5 })
    fakeScoringApi.failNext('getRoundsByMatch')

    const board = await mountScoreBoard()

    expect(board.text()).toContain('Could not load this Match')
    await expect(tap(board, 'Ana', 'Score 3')).rejects.toThrow('disabled')

    await buttonWithText(board, 'Try again')!.trigger('click')
    await flushPromises()

    expect(board.text()).not.toContain('Could not load this Match')
    expect(roundTotals(board, 'Ana')[0]).toBe('5')
  })
})
