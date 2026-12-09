// The signed-in User's default Ruleset (Settings > Scoring). It is stored on
// the server, so every Client signed in to the User shares it. A new Event and
// a new Casual Match start on it; existing ones keep their own Ruleset.

import { readonly, ref, type Ref } from 'vue'
import { getAccount, isSignedIn } from './api'
import { DEFAULT_RULESET, rulesetOrDefault, type Ruleset } from './scoring/rules'

const current = ref<Ruleset>(DEFAULT_RULESET)

/** The last known default; IATF until it loads, and when signed out. */
export const defaultRuleset = readonly(current)

/** Fetch the default from the server. Never rejects: on failure the last known value stays. */
export async function loadDefaultRuleset(): Promise<Ruleset> {
  if (!isSignedIn()) {
    current.value = DEFAULT_RULESET
    return current.value
  }
  try {
    current.value = rulesetOrDefault((await getAccount()).default_ruleset)
  } catch (e) {
    console.warn('Could not load the default Ruleset; using the last known one', e)
  }
  return current.value
}

/** Show a default the caller already has (a Settings save's reply). */
export function setDefaultRuleset(value: string | null | undefined): void {
  current.value = rulesetOrDefault(value)
}

/** Start `choice` on the last known default, then move it to the server's
 * value once that arrives, unless Staff changed it in the meantime. */
export async function startOnDefault(choice: Ref<Ruleset>): Promise<void> {
  const seeded = (choice.value = current.value)
  const loaded = await loadDefaultRuleset()
  if (choice.value === seeded) choice.value = loaded
}
