import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import { fakeScoringApi } from '../../__tests__/fakeScoringApi'
import { eventMatch } from '../../__tests__/scoringFixtures'

vi.mock('../../api', async () => (await import('../../__tests__/fakeScoringApi')).fakeApiModule())

const { useMatchSync } = await import('../useMatchSync')
const { useMatchScoring } = await import('../useMatchScoring')
const { throwOutbox, RETRY_FIRST_MS } = await import('../../throwOutbox')

async function openEventMatch(totalRounds = 3) {
  const props = reactive({
    player1Name: 'Ana', player2Name: 'Ben', totalRounds, matchContext: eventMatch(), ruleset: 'iatf' as const,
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
})
