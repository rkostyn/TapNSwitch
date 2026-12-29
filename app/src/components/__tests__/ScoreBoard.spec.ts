import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fakeScoringApi } from '../../__tests__/fakeScoringApi'
import { eventMatch } from '../../__tests__/scoringFixtures'
import { GHOST_PLAYER_ID } from '../../config'
import { buttonWithText, mountScoreBoard, padShown, roundTotals, tap, throwRound, unmountScoreBoards } from './scoreBoardHarness'

vi.mock('../../api', async () => (await import('../../__tests__/fakeScoringApi')).fakeApiModule())
vi.mock('../../matchLock', () => ({ releaseMatch: vi.fn() }))

const { throwOutbox, RETRY_FIRST_MS } = await import('../../throwOutbox')
const { DOUBLE_TAP_MS } = await import('../../composables/useMatchScoring')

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

  it('says so when the Match was deleted while it was being scored, and stops saving', async () => {
    vi.useFakeTimers()
    try {
      const board = await mountScoreBoard()
      await tap(board, 'Ana', 'Score 5')
      fakeScoringApi.refuseNext('submitThrow', 404, 'Match not found')
      fakeScoringApi.refuseNext('getMatch', 404, 'Match not found')
      const sent = fakeScoringApi.endpoints.submitThrow.mock.calls.length

      await tap(board, 'Ben', 'Score 3')
      await vi.advanceTimersByTimeAsync(10 * RETRY_FIRST_MS)

      expect(fakeScoringApi.endpoints.submitThrow).toHaveBeenCalledTimes(sent + 1)
      expect(throwOutbox.pending('match-1')).toEqual([])
      expect(board.find('.sync-error').text()).toContain('This Match was deleted, or its Event was')
      expect(buttonWithText(board, 'Try again')).toBeUndefined()
      await expect(tap(board, 'Ana', 'Score 5')).rejects.toThrow('disabled')

      await buttonWithText(board, 'Back to Events')!.trigger('click')
      expect(board.emitted('matchDone')).toHaveLength(1)
    } finally {
      vi.useRealTimers()
    }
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

describe('ScoreBoard correcting scores around the Tie Breaker', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    fakeScoringApi.reset()
    localStorage.clear()
    throwOutbox.reload()
  })
  afterEach(() => {
    unmountScoreBoards()
    vi.useRealTimers()
  })

  const ONES = [1, 1, 1, 1, 1]
  const cell = (board: VueWrapper, player: 'Ana' | 'Ben', row: number) => {
    // Player 1 stands on the left in Round 1 and in the Tie Breaker
    return board.findAll('.scoreboard-rows .scoreboard-row')[row]!.findAll('.score-cell')[player === 'Ana' ? 0 : 1]!.find('button')
  }

  async function click(board: VueWrapper, text: string) {
    await buttonWithText(board, text)!.trigger('click')
    await flushPromises()
  }

  async function replace(board: VueWrapper, player: 'Ana' | 'Ben', row: number, button: string) {
    await cell(board, player, row).trigger('click')
    await tap(board, player, button)
    vi.advanceTimersByTime(DOUBLE_TAP_MS) // the next tap is no double tap
  }

  const viewRound1 = (board: VueWrapper) => board.findAll('.round-head')[0]!.trigger('click')

  /** A two-Round Match level on its Rounds, its Tie Breaker started. */
  async function twoRoundsLevelInTieBreaker() {
    const board = await mountScoreBoard({ totalRounds: 2 })
    await throwRound(board, ['Ana', ONES], ['Ben', ONES])
    await click(board, 'Start Round 2')
    await throwRound(board, ['Ben', ONES], ['Ana', ONES])
    await click(board, 'Start Tie Breaker')
    return board
  }

  it('leaves the Tie Breaker for the Rounds when a Round edit splits them, also after a reload', async () => {
    const board = await twoRoundsLevelInTieBreaker()
    await tap(board, 'Ben', 'Score 5')

    await viewRound1(board)
    await replace(board, 'Ana', 0, 'Score 3')
    await click(board, 'tap to return')

    const second = await mountScoreBoard({ totalRounds: 2 })
    for (const shown of [board, second]) {
      expect(shown.find('.scoreboard-round').text()).toContain('Round 2 of 2')
      expect(shown.find('.tiebreak-hint').exists()).toBe(false)
      expect(buttonWithText(shown, 'Finish Match')!.text()).toBe('Ana wins — Finish Match')
    }
  })

  it('names the winner on Rounds, not the Tie Breaker’s, once the Match is no longer level', async () => {
    const board = await twoRoundsLevelInTieBreaker()
    await tap(board, 'Ana', 'Score 3')
    await tap(board, 'Ben', 'Score 5')
    expect(buttonWithText(board, 'Finish Match')!.text()).toContain('Ben wins')

    await viewRound1(board)
    await replace(board, 'Ana', 0, 'Score 3')
    await click(board, 'tap to return')

    expect(buttonWithText(board, 'Finish Match')!.text()).toContain('Ana wins')
  })

  it('resumes the Tie Breaker where it was when another edit makes the Match level again', async () => {
    const board = await twoRoundsLevelInTieBreaker()
    await tap(board, 'Ben', 'Score 5')
    await viewRound1(board)
    await replace(board, 'Ana', 0, 'Score 3')
    await replace(board, 'Ana', 0, 'Score 1')
    await click(board, 'tap to return')

    expect(board.find('.tiebreak-hint').text()).toContain('Sudden death — Bulls')
    await tap(board, 'Ana', 'Score 5')

    expect(fakeScoringApi.tieBreaker('match-1').map(a => a.throws.map(t => [t.player_id, t.points]))).toEqual([
      [['p2', 5], ['p1', 5]],
    ])
  })

  it('corrects the Throw that decided the Match, until it is finished', async () => {
    const board = await twoRoundsLevelInTieBreaker()
    await tap(board, 'Ana', 'Score 5')
    await tap(board, 'Ben', 'Score 3')

    await cell(board, 'Ben', 0).trigger('click')
    // A Tie Breaker Throw is replaced, never deleted
    expect(board.find('[aria-label="Delete score"]').exists()).toBe(false)
    await tap(board, 'Ben', 'Score 5')

    expect(board.find('.tiebreak-hint').text()).toContain('Sudden death — Clutch')
    expect(fakeScoringApi.tieBreaker('match-1')[0]!.throws.map(t => t.points)).toEqual([5, 5])
  })

  it('leaves the Throws of an earlier attempt alone', async () => {
    const board = await twoRoundsLevelInTieBreaker()
    await tap(board, 'Ana', 'Score 3')
    await tap(board, 'Ben', 'Score 3')
    await tap(board, 'Ana', 'Score 1')

    await cell(board, 'Ana', 0).trigger('click')
    expect(board.find('.score-btn.selected').exists()).toBe(false)
    await cell(board, 'Ana', 1).trigger('click')
    expect(board.find('.score-btn.selected').exists()).toBe(true)
  })

  /** A one-Round Match Ana won 5 to 1, finished, open for editing. */
  async function finishedMatch(options = eventMatch().options) {
    const round = fakeScoringApi.seedRound('match-1', 1)
    for (const [player, axes] of [['p1', [5, 0, 0, 0, 0]], ['p2', [1, 0, 0, 0, 0]]] as const) {
      for (const points of axes) fakeScoringApi.seedThrow({ player_id: player, round_id: round.round_id, match_id: 'match-1', points })
    }
    fakeScoringApi.seedFinished('match-1')
    return mountScoreBoard({ totalRounds: 1, matchContext: eventMatch({ isFinished: true, options }) })
  }

  it('Reopens a finished Match with its scores', async () => {
    const board = await finishedMatch()
    expect(buttonWithText(board, 'Finish Match')).toBeUndefined()

    await click(board, 'Reopen Match')

    expect(fakeScoringApi.endpoints.reopenMatch).toHaveBeenCalledWith('match-1')
    expect(roundTotals(board, 'Ana')).toEqual(['5'])
    expect(buttonWithText(board, 'Done Editing')).toBeUndefined()
    expect(buttonWithText(board, 'Reopen Match')).toBeUndefined()
    await click(board, 'Finish Match')
    expect(fakeScoringApi.finished).toEqual(['match-1'])
  })

  it('shows why the server won’t Reopen a Match', async () => {
    const board = await finishedMatch()
    fakeScoringApi.refuseNext('reopenMatch', 409, 'The winner has gone through, so the Match can’t be reopened')

    await click(board, 'Reopen Match')

    expect(board.text()).toContain('The winner has gone through')
    expect(buttonWithText(board, 'Done Editing')).toBeDefined()
  })

  it('offers the Tie Breaker once an edit leaves a finished Match level', async () => {
    const board = await finishedMatch()
    fakeScoringApi.reopenOnNextEdit()

    await replace(board, 'Ben', 0, 'Score 5')

    expect(buttonWithText(board, 'Start Tie Breaker')).toBeDefined()
    expect(buttonWithText(board, 'Done Editing')).toBeUndefined()
  })

  it('offers Finish when a second edit settles a Match the first one had Reopened', async () => {
    const board = await finishedMatch()
    fakeScoringApi.reopenOnNextEdit()
    // Both edits are on their way before either is answered
    let send = () => {}
    const editThrow = fakeScoringApi.endpoints.editThrow
    const real = editThrow.getMockImplementation()!
    editThrow.mockImplementationOnce(async (...args) => {
      await new Promise<void>(resolve => { send = resolve })
      return real(...args)
    })
    await replace(board, 'Ben', 0, 'Score 5')
    await replace(board, 'Ben', 1, 'Score 3')
    send()
    await flushPromises()

    expect(roundTotals(board, 'Ben')).toEqual(['8'])
    expect(buttonWithText(board, 'Done Editing')).toBeUndefined()
    await click(board, 'Finish Match')
    expect(fakeScoringApi.finished).toEqual(['match-1'])
  })

  it('leaves a level Match finished with Tie breaker off', async () => {
    const board = await finishedMatch({ ...eventMatch().options, tiebreakers: false })

    await replace(board, 'Ben', 0, 'Score 5')

    expect(buttonWithText(board, 'Start Tie Breaker')).toBeUndefined()
    expect(buttonWithText(board, 'Done Editing')).toBeDefined()
  })

  it('keeps a Match finished whose levelling edit the server refused', async () => {
    const board = await finishedMatch()
    fakeScoringApi.refuseNext('editThrow', 409, 'The winner has gone through')

    await replace(board, 'Ben', 0, 'Score 5')

    expect(roundTotals(board, 'Ben')).toEqual(['1'])
    expect(buttonWithText(board, 'Done Editing')).toBeDefined()
  })

  it('takes no new Throw once Out of reach ends the Round, live or in review', async () => {
    const options = { ...eventMatch().options, outOfReach: true }
    const board = await mountScoreBoard({ totalRounds: 2, matchContext: eventMatch({ options }) })
    await throwRound(board, ['Ana', [5, 5, 5]], ['Ben', [0, 0, 0]])

    await expect(tap(board, 'Ana', 'Score 5')).rejects.toThrow('disabled')
    await click(board, 'Start Round 2')
    await viewRound1(board)
    await expect(tap(board, 'Ben', 'Score 5')).rejects.toThrow('disabled')

    // Ana's 5s were 1s: Ben can catch up again
    for (const row of [0, 1, 2]) await replace(board, 'Ana', row, 'Score 1')
    await tap(board, 'Ben', 'Score 5')
    expect(roundTotals(board, 'Ben')[0]).toBe('5')
  })
})

describe('ScoreBoard taps', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    fakeScoringApi.reset()
    localStorage.clear()
    throwOutbox.reload()
  })
  afterEach(() => {
    unmountScoreBoards()
    vi.unstubAllGlobals()
    vi.useRealTimers()
  })

  const scores = (board: VueWrapper) => board.findAll('.score-btn')
  const points = (player: string) => fakeScoringApi.throws.filter(t => t.player_id === player).map(t => t.points)
  const pressKey = async (key: string, repeat = false) => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key, repeat }))
    await flushPromises()
  }

  it('deselects a selected score tapped again; only its ✕ deletes it', async () => {
    const board = await mountScoreBoard()
    await throwRound(board, ['Ana', [5]], ['Ben', [3]])

    await scores(board)[0]!.trigger('click')
    await scores(board)[0]!.trigger('click')
    await flushPromises()

    expect(board.find('.score-btn.selected').exists()).toBe(false)
    expect(points('p1')).toEqual([5])

    await scores(board)[0]!.trigger('click')
    await board.find('[aria-label="Delete score"]').trigger('click')
    await flushPromises()
    expect(points('p1')).toEqual([])
  })

  it('ignores a held number key', async () => {
    await mountScoreBoard()

    await pressKey('3')
    await pressKey('3', true)
    await pressKey('3', true)

    expect(fakeScoringApi.throws.map(t => t.points)).toEqual([3])
  })

  it('replaces a selected score once on a double tap, entering nothing else', async () => {
    const board = await mountScoreBoard()
    await throwRound(board, ['Ana', [5]], ['Ben', [3]])

    await scores(board)[0]!.trigger('click')
    await tap(board, 'Ana', 'Score 1')
    await tap(board, 'Ana', 'Score 1')

    expect(points('p1')).toEqual([1])
    vi.advanceTimersByTime(DOUBLE_TAP_MS)
    await tap(board, 'Ana', 'Score 1')
    expect(points('p1')).toEqual([1, 1])
  })

  it('replaces once on a double tap in review too', async () => {
    const board = await mountScoreBoard()
    await throwRound(board, ['Ana', [1, 1, 1, 1, 1]], ['Ben', [1, 1, 1, 1, 1]])
    await buttonWithText(board, 'Start Round 2')!.trigger('click')
    await board.findAll('.round-head')[0]!.trigger('click')
    // Ana's last score is gone, so the Round has room for another
    await scores(board)[8]!.trigger('click')
    await board.find('[aria-label="Delete score"]').trigger('click')

    await scores(board)[0]!.trigger('click')
    await tap(board, 'Ana', 'Score 3')
    await tap(board, 'Ana', 'Score 3')

    expect(points('p1')).toEqual([3, 1, 1, 1])
  })

  it('shows a Drop as a "D" that is read out as a Drop', async () => {
    const board = await mountScoreBoard()
    await tap(board, 'Ana', 'Score Drop')

    const drop = scores(board)[0]!.find('[aria-label="Drop"]')
    expect(drop.text()).toBe('D')
    expect(scores(board)[0]!.text()).toBe('D')
  })

  describe('the pad shown on a narrow screen', () => {
    const ONES = [1, 1, 1, 1, 1]
    const tab = (board: VueWrapper, name: string) => board.findAll('.tab-btn').find(b => b.text() === name)!.trigger('click')

    it('is that of whoever throws next, named on the pad', async () => {
      const board = await mountScoreBoard({ totalRounds: 1 })
      expect(padShown(board)).toBe('Ana')
      expect(board.find('.tab-panel.active .pad-name').text()).toBe('Ana')
      await tap(board, 'Ana', 'Score 1')
      expect(padShown(board)).toBe('Ben')
      await tap(board, 'Ben', 'Score 1')
      expect(padShown(board)).toBe('Ana')
    })

    it('goes to the first to throw when a Round or a Tie Breaker attempt starts', async () => {
      const board = await mountScoreBoard({ totalRounds: 2 })
      await throwRound(board, ['Ana', ONES], ['Ben', ONES])
      await buttonWithText(board, 'Start Round 2')!.trigger('click')
      // Sides swap in Round 2: Ben is on the left
      expect(padShown(board)).toBe('Ben')
      await throwRound(board, ['Ben', ONES], ['Ana', ONES])
      await tab(board, 'Ben')
      await buttonWithText(board, 'Start Tie Breaker')!.trigger('click')
      expect(padShown(board)).toBe('Ana')
      await tap(board, 'Ana', 'Score 1')
      expect(padShown(board)).toBe('Ben')
      await tap(board, 'Ben', 'Score 1')
      expect(padShown(board)).toBe('Ana')
    })

    it('stays on the Player in a Ghost Match, on either side', async () => {
      const board = await mountScoreBoard({
        player1Name: 'Ghost', totalRounds: 2, matchContext: eventMatch({ player1Id: GHOST_PLAYER_ID }),
      })
      expect(padShown(board)).toBe('Ben')
      for (let i = 0; i < 5; i++) await tap(board, 'Ben', 'Score 1')
      await scores(board)[0]!.trigger('click') // the Ghost's 0
      expect(padShown(board)).toBe('Ben')
      await buttonWithText(board, 'Start Round 2')!.trigger('click')
      expect(padShown(board)).toBe('Ben')
    })

    it('is that of a selected score’s Player, then back to whoever throws next', async () => {
      const board = await mountScoreBoard()
      await throwRound(board, ['Ana', [5]], ['Ben', [3]])
      await scores(board)[1]!.trigger('click')
      expect(padShown(board)).toBe('Ben')
      await tap(board, 'Ben', 'Score 1')
      expect(padShown(board)).toBe('Ana')
    })

    it('can be switched by hand, and follows on from there', async () => {
      const board = await mountScoreBoard()
      await tab(board, 'Ben')
      expect(padShown(board)).toBe('Ben')
      await tap(board, 'Ben', 'Score 1')
      expect(padShown(board)).toBe('Ana')
    })

    it('takes a double tap as one Throw, not one for each Player', async () => {
      vi.stubGlobal('matchMedia', () => ({ matches: true }))
      const board = await mountScoreBoard()

      await tap(board, 'Ana', 'Score 5')
      await tap(board, 'Ben', 'Score 5')
      expect(fakeScoringApi.throws).toHaveLength(1)

      vi.advanceTimersByTime(DOUBLE_TAP_MS)
      await tap(board, 'Ben', 'Score 3')
      expect(points('p2')).toEqual([3])
    })
  })
})

describe('ScoreBoard editing a finished Bracket Match', () => {
  const WINNER_MOVED_ON = 'The winner of this Bracket Match has already gone through to the next Bracket Round, '
    + 'so a score change that would change the winner is refused'

  beforeEach(() => {
    fakeScoringApi.reset()
    localStorage.clear()
    throwOutbox.reload()
  })
  afterEach(() => unmountScoreBoards())

  /** A one-Round Bracket Match Ana won 3 to 1, finished, open for editing. */
  async function finishedSemi() {
    const round = fakeScoringApi.seedRound('match-1', 1)
    for (const [player, axes] of [['p1', [3, 0, 0, 0, 0]], ['p2', [1, 0, 0, 0, 0]]] as const) {
      for (const points of axes) {
        fakeScoringApi.seedThrow({
          player_id: player, round_id: round.round_id, match_id: 'match-1', event_id: 'event-1',
          points, clutch_called: false, is_drop: false,
        })
      }
    }
    fakeScoringApi.seedFinished('match-1')
    return mountScoreBoard({ totalRounds: 1, matchContext: eventMatch({ bracket: true, isFinished: true }) })
  }

  it('shows the server’s refusal and its score, not the refused edit', async () => {
    const board = await finishedSemi()
    fakeScoringApi.refuseNext('editThrow', 409, WINNER_MOVED_ON)

    // Ben's 1 becomes a 5, which would make him the winner
    await board.findAll('.score-btn')[1]!.trigger('click')
    await tap(board, 'Ben', 'Score 5')
    await flushPromises()

    expect(board.text()).toContain(WINNER_MOVED_ON)
    expect(roundTotals(board, 'Ben')).toEqual(['1'])
    expect(board.findAll('.score-btn')[1]!.text()).toBe('1')
    expect(fakeScoringApi.throws.filter(t => t.player_id === 'p2').map(t => t.points)).toEqual([1, 0, 0, 0, 0])
  })

  it('puts back a score whose delete the server refused', async () => {
    const board = await finishedSemi()
    fakeScoringApi.refuseNext('deleteThrow', 409, WINNER_MOVED_ON)

    // Without Ana's 3, Ben would win
    await board.findAll('.score-btn')[0]!.trigger('click')
    await board.find('[aria-label="Delete score"]').trigger('click')
    await flushPromises()

    expect(board.text()).toContain(WINNER_MOVED_ON)
    expect(roundTotals(board, 'Ana')).toEqual(['3'])
    expect(fakeScoringApi.throws.filter(t => t.player_id === 'p1')).toHaveLength(5)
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

  it('refuses for good, without retrying, a save into a Match finished elsewhere', async () => {
    const board = await mountScoreBoard()
    fakeScoringApi.refuseNext('submitThrow', 423, 'Match is finished')

    await tap(board, 'Ana', 'Score 5')
    await retry()

    expect(fakeScoringApi.endpoints.submitThrow).toHaveBeenCalledTimes(1)
    expect(board.text()).toContain('Match is finished')
    expect(unsavedMarks(board)).toHaveLength(0)
  })
})

describe('ScoreBoard after another Client takes the Match over', () => {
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

  const unsavedMarks = (board: Awaited<ReturnType<typeof mountScoreBoard>>) => board.findAll('[aria-label="Unsaved"]')

  /** A board whose first save the server refused: another Client holds the Match. */
  async function boardTakenOver() {
    const board = await mountScoreBoard()
    fakeScoringApi.refuseNextAsNotHolder('submitThrow', 'ipad-two')
    await tap(board, 'Ana', 'Score 5')
    await tap(board, 'Ben', 'Score 3')
    return board
  }

  it('holds this Client’s scores and says another Client has the Match, without retrying them', async () => {
    const board = await boardTakenOver()
    await vi.advanceTimersByTimeAsync(60_000)
    await flushPromises()

    expect(board.text()).toContain('Another Client has this Match')
    expect(unsavedMarks(board)).toHaveLength(2)
    expect(fakeScoringApi.endpoints.submitThrow).toHaveBeenCalledTimes(1)
    expect(fakeScoringApi.throws).toEqual([])
  })

  it('keeps holding them after a reload, so they never land late', async () => {
    await boardTakenOver()

    throwOutbox.reload()
    throwOutbox.resume()
    await vi.advanceTimersByTimeAsync(60_000)
    await flushPromises()

    expect(fakeScoringApi.endpoints.submitThrow).toHaveBeenCalledTimes(1)
    expect(fakeScoringApi.throws).toEqual([])
  })

  it('drops the held scores with a message once the Match is opened on this Client again', async () => {
    await boardTakenOver()
    unmountScoreBoards()

    const reopened = await mountScoreBoard()

    expect(reopened.text()).toContain('2 scores from this Client were not saved')
    expect(unsavedMarks(reopened)).toHaveLength(0)
    expect(throwOutbox.pending('match-1')).toEqual([])
    expect(fakeScoringApi.throws).toEqual([])
  })
})

describe('ScoreBoard leaving a finished Match after editing it', () => {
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

  it('holds Done Editing, which lets the Match go, until every score is saved', async () => {
    const round = fakeScoringApi.seedRound('match-1', 1)
    for (const player of ['p1', 'p2']) {
      for (let i = 0; i < 5; i++) {
        fakeScoringApi.seedThrow({ player_id: player, round_id: round.round_id, match_id: 'match-1', points: 1 })
      }
    }
    fakeScoringApi.seedFinished('match-1')
    const board = await mountScoreBoard({ totalRounds: 1, matchContext: eventMatch({ isFinished: true }) })
    fakeScoringApi.failNext('editThrow')

    await board.findAll('.score-btn')[0]!.trigger('click')
    await tap(board, 'Ana', 'Score 5')

    expect(board.find('.new-game-btn').attributes('disabled')).toBeDefined()
    await vi.advanceTimersByTimeAsync(RETRY_FIRST_MS * 2)
    await flushPromises()
    expect(board.find('.new-game-btn').attributes('disabled')).toBeUndefined()
    expect(board.find('.new-game-btn').text()).toContain('Done Editing')
  })
})
