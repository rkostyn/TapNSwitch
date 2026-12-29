<script setup lang="ts">
  import { ref, computed, watch } from 'vue'
  import { RULESETS, type Ruleset } from '../scoring/rules'
  import type { ScorePayload } from '../scoring/types'

  const props = defineProps<{
    playerName: string
    mirrored?: boolean
    disabled: boolean
    clutchAvailable: boolean
    /** The Match's Ruleset */
    ruleset: Ruleset
  }>()
  const emit = defineEmits<{ score: [payload: ScorePayload] }>()

  interface ScoreButton {
    clutch?: false
    text: string
    value: number
    color: string
    drop?: boolean
    disabled?: boolean
  }
  /** The Clutch / Cancel toggle, which keeps its place in both grids. */
  interface ClutchButton {
    clutch: true
  }
  type PadButton = ScoreButton | ClutchButton

  /** Each score keeps its colour on every pad. */
  const SCORE_COLORS: Record<number, string> = {
    0: 'orange', 1: 'blue', 2: 'pink', 3: 'red', 4: 'cyan', 5: 'purple', 6: 'brown', 7: 'green',
  }

  const scoreButton = (value: number): ScoreButton => ({ text: String(value), value, color: SCORE_COLORS[value] ?? 'gray' })
  const blankButton: ScoreButton = { text: '-', value: 0, color: 'gray', disabled: true }
  const dropButton: ScoreButton = { text: 'Drop', value: 0, color: 'gray', drop: true }

  const description = computed(() => RULESETS[props.ruleset])
  // With no Drop beside it, Clutch / Cancel is a wide button across both columns
  const wideClutch = computed(() => !description.value.drop)

  // The Ruleset's normal scores (0 means the axe hit the board outside the
  // rings), then the Clutch circle, which switches the grid to Clutch scoring,
  // and Drop (scores 0, recorded as a drop) when the Ruleset has one.
  const regularButtons = computed<PadButton[]>(() => [
    ...description.value.scores.map(scoreButton),
    { clutch: true },
    ...(description.value.drop ? [dropButton] : []),
  ])

  // A called Clutch shows only the Clutch scores; the unused circles are greyed
  // out, and Drop and Clutch (now Cancel) stay put so they're always where expected.
  const clutchButtons = computed<PadButton[]>(() => {
    const { scores, clutchScores, drop } = description.value
    const blanks = Math.max(0, scores.length - clutchScores.length)
    return [
      ...clutchScores.map(scoreButton),
      ...Array.from({ length: blanks }, () => blankButton),
      { clutch: true },
      ...(drop ? [dropButton] : []),
    ]
  })

  const clutchMode = ref(false)

  // Clutch can only be called on the final throw; if it stops being available
  // (the side switches, a different cell is selected) fall back to regular.
  watch(() => props.clutchAvailable, (available) => { if (!available) clutchMode.value = false })

  const activeButtons = computed(() => (clutchMode.value ? clutchButtons.value : regularButtons.value))

  const displayButtons = computed(() => {
    const src = activeButtons.value
    if (!props.mirrored) return src
    const result: PadButton[] = []
    for (let i = 0; i < src.length; i += 2) {
      const a = src[i], b = src[i + 1]
      if (a === undefined) continue
      result.push(...(b !== undefined ? [b, a] : [a]))
    }
    return result
  })

  function toggleClutch() {
    clutchMode.value = !clutchMode.value
  }

  function pick(item: ScoreButton) {
    if (item.disabled) return
    const clutch = clutchMode.value
    clutchMode.value = false
    emit('score', { points: item.value, clutch, drop: !!item.drop })
  }

  function buttonLabel(item: ScoreButton) {
    if (item.disabled) return 'Unavailable'
    const mode = clutchMode.value ? 'clutch ' : ''
    return `${mode}Score ${item.text}`
  }
</script>

<template>
  <div class="score-pad">
    <div class="pad-name" aria-hidden="true">{{ playerName }}</div>
    <div class="grid-container" role="group" :aria-label="`${playerName} scoring pad`">
      <div v-for="(item, idx) in displayButtons" :key="idx" class="grid-child" :class="{ wide: item.clutch && wideClutch }">
        <button
          v-if="item.clutch"
          :class="[wideClutch ? 'button-wide' : 'button-circle', clutchMode ? 'color-red' : 'color-teal']"
          :disabled="props.disabled || !props.clutchAvailable"
          @click="toggleClutch"
        >{{ clutchMode ? 'Cancel' : 'Clutch' }}</button>
        <button
          v-else
          class="button-circle"
          :class="`color-${item.color}`"
          :disabled="props.disabled || item.disabled"
          :aria-label="buttonLabel(item)"
          @click="pick(item)"
        >{{ item.text }}</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.score-pad {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 20px;
}

/* Only one pad shows on a narrow screen: say whose it is */
.pad-name {
  display: none;
  max-width: 100%;
  font-size: 1.2rem;
  font-weight: bold;
  color: #e2e8f0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

@media (max-width: 1023px) {
  .pad-name {
    display: block;
  }
}

.grid-container {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: clamp(12px, 3vw, 20px);
  width: min(100%, 260px);
}

.grid-child {
  display: flex;
  justify-content: center;
}

.grid-child.wide {
  grid-column: 1 / -1;
}

.button-circle,
.button-wide {
  display: flex;
  justify-content: center;
  align-items: center;
  text-align: center;
  width: clamp(88px, 24vw, 120px);
  height: clamp(88px, 24vw, 120px);
  border-radius: 100%;
  border: none;
  font-family: inherit;
  font-size: clamp(1.1rem, 3.5vw, 1.45rem);
  font-weight: bold;
  color: #fff;
  cursor: pointer;
}

.button-wide {
  width: 90%;
  height: clamp(58px, 14.4vw, 76px);
  border-radius: 999px;
}

@media (prefers-reduced-motion: no-preference) {
  .button-circle:active,
  .button-wide:active {
    transition: 0.3s;
    transform: scale(1.08);
  }
}

.button-circle:disabled,
.button-wide:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.color-blue   { background: #3b82f6; }
.color-red    { background: #ef4444; }
.color-purple { background: #8b5cf6; }
.color-orange { background: #f59e0b; }
.color-green  { background: #059669; }
.color-gray   { background: #6b7280; }
.color-pink   { background: #db2777; }
.color-cyan   { background: #0891b2; }
.color-brown  { background: #92400e; }
.color-teal   { background: #047857; }
</style>
