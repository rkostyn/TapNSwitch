import { describe, expect, it } from 'vitest'
import { matchSettingsRuleset } from '../matchSettings'

describe('Match Settings Ruleset', () => {
  it('opens on the Ruleset of the Casual Match being scored, not the default', () => {
    expect(matchSettingsRuleset({ groupRuleset: null, scoreboardRuleset: 'urban', scoreboard: 'casual' }))
      .toEqual({ ruleset: 'urban', setByEvent: false })
  })

  it('starts a new Casual Match on the default once the Match on the scoring screen is done', () => {
    expect(matchSettingsRuleset({ groupRuleset: null, scoreboardRuleset: 'urban', scoreboard: 'done' }))
      .toEqual({ ruleset: null, setByEvent: false })
  })

  it("shows the Ruleset of an Event's Match on the scoring screen, set by the Event", () => {
    expect(matchSettingsRuleset({ groupRuleset: null, scoreboardRuleset: 'urban', scoreboard: 'event' }))
      .toEqual({ ruleset: 'urban', setByEvent: true })
  })

  it('shows the Ruleset of the Event picked in the header, whatever is on the scoring screen', () => {
    for (const scoreboard of ['event', 'casual', 'done'] as const) {
      expect(matchSettingsRuleset({ groupRuleset: 'iatf', scoreboardRuleset: 'urban', scoreboard }))
        .toEqual({ ruleset: 'iatf', setByEvent: true })
    }
  })
})
