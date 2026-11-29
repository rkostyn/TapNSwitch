// What a scoring iPad publishes to its lane (PUT /tv/lane/{lane_id}) for the
// lane TV to show. Sides are as the throwers stand for the live round.

export interface TvThrow {
  value: number
  drop?: boolean
}

export interface TvRoundRow {
  round: number
  /** Player 1's and player 2's totals, null until the round starts */
  t1: number | null
  t2: number | null
  status: string
}

export interface TvSnapshot {
  match_id: string
  event_id: string | null
  player1Name: string
  player2Name: string
  leftName: string
  rightName: string
  leftScores: Array<TvThrow | null>
  rightScores: Array<TvThrow | null>
  totalRounds: number
  displayRound: number
  roundRows: TvRoundRow[]
  eventName: string
  gameWinner: string | null
  showTiebreak: boolean
  updatedAt: number
}
