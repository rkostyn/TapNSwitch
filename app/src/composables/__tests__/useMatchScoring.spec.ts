import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import { fakeScoringApi } from '../../__tests__/fakeScoringApi'
import { eventMatch } from '../../__tests__/scoringFixtures'
import { GHOST_PLAYER_ID } from '../../config'

vi.mock('../../api', async () => (await import('../../__tests__/fakeScoringApi')).fakeApiModule())

const { useMatchSync } = await import('../useMatchSync')
const { useMatchScoring } = await import('../useMatchScoring')
const { throwOutbox, RETRY_FIRST_MS } = await import('../../throwOutbox')

async function openEventMatch(totalRounds = 3, matchContext = eventMatch()) {
  const props = reactive({
    player1Name: 'Ana', player2Name: 'Ben', totalRounds, matchContext, ruleset: 'iatf' as const,
  })
  const sync = useMatchSync(() => props.matchContext)
  const scoring = useMatchScoring(props, sync)
  await scoring.reset()
  return Object.assign(scoring, { sync })
}

type Scoring = Awaited<ReturnType<typeof openEventMatch>>

// Players alternate, Ana first, one Throw each per pair of points
async function throwRound(scoring: Scoring, ana: number[], ben: number[]) {
  for (let i = 0; i < ana.length; i++) {
    scoring.score(1, { points: ana[i]!, clutch: false })
    scoring.score(2, { points: ben[i]!, clutch: false })
  }
  await flushPromises()
}

const savedPoints = (playerId: string) =>
  fakeScoringApi.throws.filter(t => t.player_id === playerId).map(t => t.points)

const ana = (scoring: Scoring, index: number) => scoring.displayScores1.value[index] ?? null

describe('useMatchScoring', () => {
  beforeEach(() => {
    fakeScoringApi.reset()
    localStorage.clear()
    throwOutbox.reload()
  })

  it('scores a Round: totals each Player, names the Round winner and saves every Throw', async () => {
    const scoring = await openEventMatch()

    await throwRound(scoring, [5, 3, 3, 1, 0], [3, 3, 1, 1, 0])

    expect(scoring.roundComplete.value).toBe(true)
    expect(scoring.allRoundRows.value[0]).toEqual({ round: 1, t1: 12, t2: 8, status: 'p1' })
    expect(savedPoints('p1')).toEqual([5, 3, 3, 1, 0])
    expect(savedPoints('p2')).toEqual([3, 3, 1, 1, 0])
    expect(new Set(fakeScoringApi.throws.map(t => t.round_id)).size).toBe(1)
  })

  it('locks a Player out until the other has thrown', async () => {
    const scoring = await openEventMatch()

    scoring.score(1, { points: 3, clutch: false })

    expect(scoring.player1Disabled.value).toBe(true)
    expect(scoring.player2Disabled.value).toBe(false)
  })

  it('moves on to the next Round on its own server Round', async () => {
    const scoring = await openEventMatch()
    await throwRound(scoring, [5, 3, 3, 1, 0], [3, 3, 1, 1, 0])

    scoring.nextRound()
    await throwRound(scoring, [1], [5])

    expect(scoring.currentRound.value).toBe(2)
    expect(scoring.displayScores1.value.map(s => s?.value ?? null)).toEqual([1, null, null, null, null])
    expect(fakeScoringApi.rounds.map(r => r.sequence)).toEqual([1, 2])
  })

  it('edits a Throw in a past Round: the Round total changes and the server keeps only the new Throw', async () => {
    const scoring = await openEventMatch()
    await throwRound(scoring, [5, 3, 3, 1, 0], [3, 3, 1, 1, 0])
    scoring.nextRound()

    scoring.viewRound(1)
    scoring.selectScore(1, 4)
    scoring.score(1, { points: 5, clutch: false })
    await flushPromises()

    expect(scoring.allRoundRows.value[0]).toEqual({ round: 1, t1: 17, t2: 8, status: 'p1' })
    expect(savedPoints('p1').sort()).toEqual([1, 3, 3, 5, 5])
    expect(fakeScoringApi.throws).toHaveLength(10)
  })

  it('rebuilds a Match from the server when it is opened again', async () => {
    const first = await openEventMatch()
    await throwRound(first, [5, 3, 3, 1, 0], [3, 3, 1, 1, 0])
    first.nextRound()
    await throwRound(first, [1], [5])

    const reopened = await openEventMatch()

    expect(reopened.currentRound.value).toBe(2)
    expect(reopened.allRoundRows.value.slice(0, 2)).toEqual([
      { round: 1, t1: 12, t2: 8, status: 'p1' },
      { round: 2, t1: 1, t2: 5, status: 'in-progress' },
    ])
  })
})

describe('useMatchScoring on venue Wi-Fi', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    fakeScoringApi.reset()
    localStorage.clear()
    throwOutbox.reload()
  })
  afterEach(() => vi.useRealTimers())

  // Run the outbox's next retry
  async function retry() {
    await vi.advanceTimersByTimeAsync(RETRY_FIRST_MS * 2)
    await flushPromises()
  }

  it('keeps a Throw whose save failed as unsaved, and retries it until the server has it', async () => {
    const scoring = await openEventMatch()
    fakeScoringApi.failNext('submitThrow')

    await throwRound(scoring, [5], [3])

    expect(scoring.sync.isUnsaved(ana(scoring, 0))).toBe(true)
    expect(savedPoints('p1')).toEqual([])
    expect(savedPoints('p2')).toEqual([])

    await retry()

    expect(savedPoints('p1')).toEqual([5])
    expect(savedPoints('p2')).toEqual([3])
    expect(scoring.sync.isUnsaved(ana(scoring, 0))).toBe(false)
  })

  it('stores a Throw once when its save landed but the answer was lost', async () => {
    const scoring = await openEventMatch()
    fakeScoringApi.loseNextResponse('submitThrow')

    await throwRound(scoring, [5], [3])
    await retry()

    expect(savedPoints('p1')).toEqual([5])
    expect(savedPoints('p2')).toEqual([3])
    expect(scoring.sync.unsavedCount.value).toBe(0)
  })

  it.each([
    [409, 'That Round isn\'t one of this Match\'s Rounds'],
    [422, 'Only the Match\'s Players throw in it'],
  ])('drops a Throw refused with %i and shows why, without retrying it', async (status, message) => {
    const scoring = await openEventMatch()
    fakeScoringApi.refuseNext('submitThrow', status, message)

    scoring.score(1, { points: 5, clutch: false })
    await flushPromises()
    await retry()

    expect(fakeScoringApi.endpoints.submitThrow).toHaveBeenCalledTimes(1)
    expect(scoring.sync.unsavedCount.value).toBe(0)
    expect(scoring.sync.syncError.value).toBe(message)
    expect(ana(scoring, 0)).toBeNull()
  })

  it('makes a Round again once the server turns out not to have it', async () => {
    const scoring = await openEventMatch()
    await throwRound(scoring, [5], [3])
    // Deleted on the server, which then refuses a Throw into it
    fakeScoringApi.reset()
    fakeScoringApi.refuseNext('submitThrow', 409, 'That Round isn\'t one of this Match\'s Rounds')
    scoring.score(1, { points: 1, clutch: false })
    await flushPromises()

    scoring.score(1, { points: 3, clutch: false })
    await flushPromises()

    expect(fakeScoringApi.rounds).toHaveLength(1)
    expect(fakeScoringApi.throws.map(t => [t.points, t.round_id])).toEqual([[3, fakeScoringApi.rounds[0]!.round_id]])
  })

  it('edits a saved Throw in place: same Throw, new score', async () => {
    const scoring = await openEventMatch()
    await throwRound(scoring, [5], [3])
    const [saved] = fakeScoringApi.throws

    scoring.selectScore(1, 0)
    scoring.score(1, { points: 1, clutch: false })
    await flushPromises()

    expect(fakeScoringApi.throws.filter(t => t.player_id === 'p1')).toEqual([{ ...saved, points: 1 }])
    expect(fakeScoringApi.endpoints.deleteThrow).not.toHaveBeenCalled()
  })

  it('leaves exactly one Throw when a slot is re-edited while its first save is still failing', async () => {
    const scoring = await openEventMatch()
    fakeScoringApi.failNext('submitThrow')
    await throwRound(scoring, [5], [3])

    scoring.selectScore(1, 0)
    scoring.score(1, { points: 1, clutch: false })
    scoring.selectScore(1, 0)
    scoring.score(1, { points: 3, clutch: false })
    await retry()

    expect(savedPoints('p1')).toEqual([3])
    expect(ana(scoring, 0)?.value).toBe(3)
    expect(scoring.sync.unsavedCount.value).toBe(0)
  })

  it('keeps unsaved Throws through a reload, shows them, and delivers them', async () => {
    const first = await openEventMatch()
    await throwRound(first, [5], [3])
    fakeScoringApi.failNext('submitThrow', 100)
    await throwRound(first, [1], [0])

    throwOutbox.reload()
    fakeScoringApi.reset()
    // The server still has what was saved before the reload
    const round = fakeScoringApi.seedRound('match-1', 1)
    fakeScoringApi.seedThrow({ player_id: 'p1', round_id: round.round_id, match_id: 'match-1', points: 5 })
    fakeScoringApi.seedThrow({ player_id: 'p2', round_id: round.round_id, match_id: 'match-1', points: 3 })
    fakeScoringApi.failNext('submitThrow')
    const reopened = await openEventMatch()

    expect(reopened.displayScores1.value.map(s => s?.value ?? null)).toEqual([5, 1, null, null, null])
    expect(reopened.displayScores2.value.map(s => s?.value ?? null)).toEqual([3, 0, null, null, null])
    expect(reopened.sync.isUnsaved(ana(reopened, 0))).toBe(false)
    expect(reopened.sync.isUnsaved(ana(reopened, 1))).toBe(true)

    await retry()

    expect(savedPoints('p1')).toEqual([5, 1])
    expect(savedPoints('p2')).toEqual([3, 0])
    expect(reopened.sync.unsavedCount.value).toBe(0)
  })

  it('refuses to finish while a Throw is unsaved', async () => {
    const scoring = await openEventMatch(1)
    fakeScoringApi.failNext('submitThrow')
    await throwRound(scoring, [5, 3, 3, 1, 0], [3, 3, 1, 1, 0])

    expect(await scoring.sync.finish()).toBe(false)
    expect(fakeScoringApi.finished).toEqual([])

    await retry()

    expect(await scoring.sync.finish()).toBe(true)
    expect(fakeScoringApi.finished).toEqual(['match-1'])
  })

  it('leaves the board unscorable when the Match fails to load', async () => {
    fakeScoringApi.failNext('getRoundsByMatch')
    const scoring = await openEventMatch()

    expect(scoring.sync.loadFailed.value).toBe(true)
    expect(scoring.padDisabled(1)).toBe(true)
    scoring.score(1, { points: 5, clutch: false })
    await flushPromises()
    expect(ana(scoring, 0)).toBeNull()
    expect(fakeScoringApi.throws).toEqual([])
  })

  describe('in the Tie Breaker', () => {
    /** A one-Round Match thrown level, its Tie Breaker started. */
    async function levelMatchInTieBreaker() {
      const scoring = await openEventMatch(1)
      await throwRound(scoring, [1, 1, 1, 1, 1], [1, 1, 1, 1, 1])
      scoring.startTiebreak()
      return scoring
    }

    const attemptThrows = () =>
      fakeScoringApi.tieBreaker('match-1').map(a => a.throws.map(t => [t.player_id, t.points]))

    it('stores a Tie Breaker Throw once when its save landed but the answer was lost', async () => {
      const scoring = await levelMatchInTieBreaker()
      fakeScoringApi.loseNextResponse('submitThrow')

      await throwRound(scoring, [5], [5])
      await retry()

      expect(attemptThrows()).toEqual([[['p1', 5], ['p2', 5]]])
      expect(scoring.sync.unsavedCount.value).toBe(0)
    })

    it('keeps unsaved Tie Breaker Throws through a reload, shows them, and delivers them in order', async () => {
      const first = await levelMatchInTieBreaker()
      await throwRound(first, [5], [5])
      fakeScoringApi.failNext('submitThrow', 100)
      await throwRound(first, [0], [0])
      first.score(1, { points: 7, clutch: true })
      await flushPromises()

      throwOutbox.reload()
      const reopened = await openEventMatch(1)

      expect(reopened.tiebreak.value?.s1.map(s => s?.value ?? null)).toEqual([5, 0, 7])
      expect(reopened.tiebreak.value?.s2.map(s => s?.value ?? null)).toEqual([5, 0, null])
      expect(reopened.tiebreak.value?.phase).toBe('clutch')
      expect(reopened.sync.isUnsaved(reopened.tiebreak.value?.s1[0])).toBe(false)
      expect(reopened.sync.isUnsaved(reopened.tiebreak.value?.s1[2])).toBe(true)

      fakeScoringApi.stopFailing('submitThrow')
      await retry()

      expect(attemptThrows()).toEqual([[['p1', 5], ['p2', 5]], [['p1', 0], ['p2', 0]], [['p1', 7]]])
      expect(reopened.sync.unsavedCount.value).toBe(0)
    })

    it('keeps an unsaved correction through a reload, shows it, and delivers it', async () => {
      const first = await levelMatchInTieBreaker()
      await throwRound(first, [5], [3])
      const [saved] = fakeScoringApi.tieBreaker('match-1')[0]!.throws
      fakeScoringApi.failNext('editTieBreakerThrow')
      first.selectScore(1, 0)
      first.score(1, { points: 1, clutch: false })
      await flushPromises()

      throwOutbox.reload()
      fakeScoringApi.failNext('editTieBreakerThrow')
      const reopened = await openEventMatch(1)
      expect(reopened.gameWinner.value).toBe('Ben')
      expect(reopened.sync.unsavedCount.value).toBe(1)
      await retry()

      expect(fakeScoringApi.tieBreaker('match-1')[0]!.throws[0]).toEqual({ ...saved, points: 1 })
      expect(reopened.sync.unsavedCount.value).toBe(0)
    })

    it('in a Ghost Match, corrects only the Player’s Throw', async () => {
      const scoring = await openEventMatch(1, eventMatch({ player2Id: GHOST_PLAYER_ID }))
      for (let i = 0; i < 5; i++) scoring.score(1, { points: 0, clutch: false })
      scoring.startTiebreak()
      scoring.score(1, { points: 5, clutch: false })
      await flushPromises()

      scoring.selectScore(2, 0)
      expect(scoring.isSelected(2, 0)).toBe(false)
      scoring.selectScore(1, 0)
      scoring.score(1, { points: 0, clutch: false })
      await flushPromises()

      expect(scoring.gameWinner.value).toBeNull()
      expect(attemptThrows()).toEqual([[['p1', 0], [GHOST_PLAYER_ID, 0]]])
    })
  })
})
