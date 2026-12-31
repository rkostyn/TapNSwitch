// The standings columns after # and Player: the steps of the Event's Ruleset
// order, left to right (see Standings in GLOSSARY.md). The API does the
// ranking; the standings screen and the Board only show it.

import type { SwissStanding } from './api'
import { rulesetOrDefault, type Ruleset } from './scoring/rules'

export interface StandingsColumn {
  /** Header on the standings screen */
  label: string
  /** Shorter header for the Board */
  boardLabel: string
  /** What the header means, on hover */
  title?: string
  value: (row: SwissStanding) => number | string
}

const orDash = (value: number | null | undefined) => value ?? '–'

const matchWins: StandingsColumn = {
  label: 'Wins', boardLabel: 'W', title: 'Match wins (a level Match counts half)', value: s => orDash(s.match_wins),
}
const roundsWon: StandingsColumn = { label: 'Rounds Won', boardLabel: 'Rds', value: s => s.rounds_won }

const COLUMNS: Record<Ruleset, StandingsColumn[]> = {
  iatf: [
    matchWins,
    roundsWon,
    { label: 'Best Round', boardLabel: 'Best', value: s => s.highest_round },
    { label: 'Points', boardLabel: 'Pts', value: s => s.points },
    {
      label: 'SoS', boardLabel: 'SoS', title: "Strength of Schedule: opponents' match wins added up",
      value: s => orDash(s.strength_of_schedule),
    },
  ],
  urban: [
    matchWins,
    roundsWon,
    {
      label: "Opp. Rounds Won", boardLabel: 'Opp Rds',
      title: "Opponents' Rounds Won: the Rounds won by this Player's opponents, added up",
      value: s => orDash(s.opponents_rounds_won),
    },
    {
      label: 'Rounds Lost', boardLabel: 'Lost', title: 'Fewer is better; a level Round is neither won nor lost',
      value: s => orDash(s.rounds_lost),
    },
  ],
}

/** The columns for an Event's Ruleset (missing or unknown: IATF). */
export function standingsColumns(ruleset: string | null | undefined): StandingsColumn[] {
  return COLUMNS[rulesetOrDefault(ruleset)]
}
