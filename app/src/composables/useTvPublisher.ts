// Publishes the live match to this device's lane (PUT /tv/lane/{lane}), where
// the lane's TV picks it up. The lane is the one a tournament match was dealt
// onto, otherwise the lane chosen for this device. Best-effort by design: a
// failed publish never interrupts scoring.

import { computed, onUnmounted, watch } from 'vue'
import { clearLane, isSignedIn, publishLane } from '../api'
import { deviceLane } from '../deviceLane'
import { THROWS, sidesSwapped as sidesSwappedFor, type Slot } from '../scoring/rules'
import type { TvSnapshot } from '../tvSnapshot'
import type { useMatchScoring, ScoringProps } from './useMatchScoring'
import type { MatchSync } from './useMatchSync'

type Scoring = ReturnType<typeof useMatchScoring>

// Coalesce bursts of changes (a throw touches several refs) into one publish
const PUBLISH_DELAY_MS = 150

function packThrows(scores: Slot[]): TvSnapshot['leftScores'] {
  return scores.map(entry => (entry ? { value: entry.value, drop: !!entry.drop } : null))
}

// The tie breaker keeps the five-slot look; extra attempts pad past it
function padTiebreak(arr: Slot[]): Slot[] {
  return arr.length >= THROWS ? arr : [...arr, ...Array<Slot>(THROWS - arr.length).fill(null)]
}

/** The lane the scoreboard publishes to and shows "next" for. */
export function useScoringLane(props: ScoringProps) {
  return computed(() => props.matchContext?.laneId || deviceLane.value)
}

export function useTvPublisher(props: ScoringProps, scoring: Scoring, sync: MatchSync) {
  const lane = useScoringLane(props)
  let publishedLane: string | null = null
  let timer: ReturnType<typeof setTimeout> | null = null

  function snapshot(): TvSnapshot {
    const tb = scoring.tiebreak.value
    const inTiebreak = scoring.showTiebreak.value && !!tb
    const swapped = sidesSwappedFor(scoring.currentRound.value, inTiebreak)
    const s1 = inTiebreak ? padTiebreak(tb.s1) : scoring.scores1.value
    const s2 = inTiebreak ? padTiebreak(tb.s2) : scoring.scores2.value
    return {
      match_id: sync.matchId.value,
      event_id: props.matchContext?.eventId ?? null,
      player1Name: props.player1Name,
      player2Name: props.player2Name,
      leftName: swapped ? props.player2Name : props.player1Name,
      rightName: swapped ? props.player1Name : props.player2Name,
      leftScores: packThrows(swapped ? s2 : s1),
      rightScores: packThrows(swapped ? s1 : s2),
      totalRounds: props.totalRounds,
      displayRound: scoring.currentRound.value,
      roundRows: scoring.allRoundRows.value,
      eventName: props.matchContext?.eventName ?? '',
      gameWinner: scoring.gameWinner.value,
      showTiebreak: scoring.showTiebreak.value,
      updatedAt: Date.now(),
    }
  }

  function publish() {
    timer = null
    const target = lane.value
    if (!isSignedIn()) return
    // Moving to another lane leaves the old lane's TV free
    if (publishedLane && publishedLane !== target) {
      const old = publishedLane
      clearLane(old).catch(e => console.warn(`Could not clear lane ${old}`, e))
    }
    publishedLane = target
    if (!target) return
    publishLane(target, snapshot()).catch(e => console.warn(`Could not publish to lane ${target}`, e))
  }

  function schedule() {
    if (timer) clearTimeout(timer)
    timer = setTimeout(publish, PUBLISH_DELAY_MS)
  }

  watch(
    [
      () => props.player1Name, () => props.player2Name, () => props.totalRounds, () => props.matchContext,
      scoring.currentRound, scoring.scores1, scoring.scores2, scoring.completedRounds, scoring.tiebreak,
      scoring.showTiebreak, scoring.gameWinner, scoring.allRoundRows, lane,
    ],
    schedule,
    { deep: true, immediate: true },
  )

  onUnmounted(() => {
    if (timer) clearTimeout(timer)
  })

  return { lane }
}
