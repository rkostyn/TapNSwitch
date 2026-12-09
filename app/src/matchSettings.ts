// Which Ruleset Match Settings shows. It must match what is being scored:
// an Event's Ruleset while an Event is active, the Ruleset of the Match on
// the scoring screen while one is going, and the User's default only for a new
// Casual Match.

import type { Ruleset } from './scoring/rules'

export interface MatchSettingsState {
  /** The Ruleset of the Event picked in the header, if any */
  groupRuleset: Ruleset | null
  /** The Ruleset the scoring screen is scoring on */
  scoreboardRuleset: Ruleset
  /** What the scoring screen holds: a Match in an Event, a Casual Match still
   * being scored, or nothing to carry on (the Match is done) */
  scoreboard: 'event' | 'casual' | 'done'
}

export interface MatchSettingsRuleset {
  /** The Ruleset to show; null for a new Casual Match, which starts on the User's default */
  ruleset: Ruleset | null
  /** The Event sets it, so Match Settings can't change it */
  setByEvent: boolean
}

export function matchSettingsRuleset(state: MatchSettingsState): MatchSettingsRuleset {
  if (state.groupRuleset !== null) return { ruleset: state.groupRuleset, setByEvent: true }
  if (state.scoreboard === 'done') return { ruleset: null, setByEvent: false }
  return { ruleset: state.scoreboardRuleset, setByEvent: state.scoreboard === 'event' }
}
