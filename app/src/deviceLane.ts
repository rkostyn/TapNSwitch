// The lane this iPad last scored a match on, so its event screen can put that
// lane's matches first. Kept per device in localStorage; reading never throws.

const KEY = 'tapnswitch.lane'

export function rememberedLane(): string | null {
  try {
    return localStorage.getItem(KEY) || null
  } catch {
    return null
  }
}

export function rememberLane(laneId: string | null | undefined): void {
  if (!laneId) return
  try {
    localStorage.setItem(KEY, laneId)
  } catch {
    // Private mode: the event screen just shows every match
  }
}
