// Mount the scoring screen (ScoreBoard) the way App.vue does, and drive it the
// way Staff do: by tapping pad buttons. The spec must mock '../../api' with
// fakeScoringApi (see that file).

import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import ScoreBoard from '../ScoreBoard.vue'
import type { MatchContext } from '../../match'
import type { Ruleset } from '../../scoring/rules'
import { eventMatch } from '../../__tests__/scoringFixtures'

export interface ScoreBoardProps {
  player1Name: string
  player2Name: string
  totalRounds: number
  matchContext: MatchContext | null
  ruleset: Ruleset
}

const mounted: VueWrapper[] = []

/** The scoring screen for an Event Match (Ana v Ben, 3 Rounds, IATF), loaded from the fake server. */
export async function mountScoreBoard(props: Partial<ScoreBoardProps> = {}) {
  const wrapper = mount(ScoreBoard, {
    props: { player1Name: 'Ana', player2Name: 'Ben', totalRounds: 3, matchContext: eventMatch(), ruleset: 'iatf', ...props },
  })
  mounted.push(wrapper)
  await flushPromises()
  return wrapper
}

/** Unmount every board, stopping their timers. Call from afterEach. */
export function unmountScoreBoards() {
  while (mounted.length) mounted.pop()!.unmount()
}

/** Tap a button (by its accessible label, e.g. 'Score 5', or its text, e.g. 'Clutch') on a Player's pad. */
export async function tap(wrapper: VueWrapper, playerName: string, button: string) {
  const pad = wrapper.find(`[aria-label="${playerName} scoring pad"]`)
  if (!pad.exists()) throw new Error(`No scoring pad for ${playerName}`)
  const target = pad.findAll('button').find(b => b.attributes('aria-label') === button || b.text() === button)
  if (!target) throw new Error(`No "${button}" button on ${playerName}'s pad`)
  if (target.attributes('disabled') !== undefined) throw new Error(`"${button}" is disabled on ${playerName}'s pad`)
  await target.trigger('click')
  await flushPromises()
}

/** Throw a whole Round: the two Players alternate, the first named first. */
export async function throwRound(wrapper: VueWrapper, first: [string, number[]], second: [string, number[]]) {
  for (let i = 0; i < first[1].length; i++) {
    await tap(wrapper, first[0], `Score ${first[1][i]}`)
    await tap(wrapper, second[0], `Score ${second[1][i]}`)
  }
}

/** Whose pad a narrow screen shows (a wide one shows both). */
export function padShown(wrapper: VueWrapper): string {
  return wrapper.find('.tab-panel.active .grid-container').attributes('aria-label')!.replace(' scoring pad', '')
}

/** A button anywhere on the board, by its text. */
export function buttonWithText(wrapper: VueWrapper, text: string) {
  return wrapper.findAll('button').find(b => b.text().includes(text))
}

/** The results table's Round totals for a Player, '–' for Rounds not thrown. */
export function roundTotals(wrapper: VueWrapper, playerName: string): string[] {
  const row = wrapper.findAll('.results-table tbody tr').find(r => r.find('th').text() === playerName)
  if (!row) throw new Error(`No results row for ${playerName}`)
  return row.findAll('td').map(td => td.text())
}
