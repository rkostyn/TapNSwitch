import type { LaneState } from './api'

export type TvProblem = 'unknown' | 'replaced' | 'offline' | null

/** Minimal EventSource surface used by a Lane TV connection. */
export interface TvStreamSource {
  readonly readyState: number
  addEventListener(type: string, listener: EventListener): void
  close(): void
}

/** Per the WHATWG EventSource spec, a non-200 HTTP status or non-event-stream response closes the stream permanently (readyState 2). */
export const STREAM_CLOSED = 2
const MAX_BACKOFF_MULTIPLIER = 10

export interface TvConnectionOptions {
  fetchState: () => Promise<LaneState>
  openStream?: () => TvStreamSource
  isNotFound: (error: unknown) => boolean
  onState: (state: LaneState) => void
  onProblem: (problem: TvProblem) => void
  pollMs?: number
}

export interface TvConnection {
  stop(): void
}

/**
 * Keep a Lane TV connected to its Lane state over server-sent events (or polling
 * where EventSource is unavailable). When a reconnect receives a non-200 HTTP
 * response (404 after link replacement, or 5xx while the API restarts), the
 * browser closes EventSource permanently; we probe `fetchState` to distinguish a
 * retired link (terminal) from a transient outage, backing off exponentially if
 * the stream keeps closing without delivering an event.
 */
export function connectLaneTv(options: TvConnectionOptions): TvConnection {
  const { fetchState, openStream, isNotFound, onState, onProblem, pollMs = 3000 } = options

  let stopped = false
  let hasLoaded = false
  let recovering = false
  let consecutiveFailures = 0
  let source: TvStreamSource | null = null
  let retryTimer: ReturnType<typeof setTimeout> | null = null

  function backoffMs(): number {
    if (consecutiveFailures <= 1) return pollMs
    const factor = Math.min(2 ** (consecutiveFailures - 1), MAX_BACKOFF_MULTIPLIER)
    return pollMs * factor
  }

  function clearTimer() {
    if (retryTimer !== null) {
      clearTimeout(retryTimer)
      retryTimer = null
    }
  }

  function closeSource() {
    if (source !== null) {
      const current = source
      source = null
      current.close()
    }
  }

  function stop() {
    stopped = true
    clearTimer()
    closeSource()
  }

  function schedule(fn: () => void, delayMs: number) {
    if (stopped || retryTimer !== null) return
    retryTimer = setTimeout(() => {
      retryTimer = null
      if (!stopped) fn()
    }, delayMs)
  }

  function accept(next: LaneState) {
    hasLoaded = true
    onState(next)
    onProblem(null)
  }

  function retireLink() {
    const terminal: TvProblem = hasLoaded ? 'replaced' : 'unknown'
    stop()
    onProblem(terminal)
  }

  function listen() {
    if (stopped || !openStream) return
    closeSource()
    const current = openStream()
    source = current

    current.addEventListener('message', event => {
      if (stopped || source !== current) return
      consecutiveFailures = 0
      accept(JSON.parse(String((event as MessageEvent).data)) as LaneState)
    })

    current.addEventListener('gone', () => {
      if (stopped || source !== current) return
      stop()
      onProblem('replaced')
    })

    current.addEventListener('error', () => {
      if (stopped || source !== current) return
      onProblem('offline')
      if (current.readyState === STREAM_CLOSED) {
        source = null
        current.close()
        consecutiveFailures++
        // First CLOSED probes immediately so a replaced link (404) shows at once;
        // repeated CLOSED errors back off so a broken SSE proxy cannot tight-loop.
        if (consecutiveFailures === 1) void recover()
        else schedule(() => { void recover() }, backoffMs())
      }
    })
  }

  async function recover() {
    if (stopped || recovering) return
    recovering = true
    clearTimer()
    let next: LaneState | null = null
    try {
      next = await fetchState()
    } catch (error) {
      if (!stopped) {
        if (isNotFound(error)) {
          retireLink()
        } else {
          consecutiveFailures++
          onProblem('offline')
          schedule(() => { void recover() }, backoffMs())
        }
      }
    } finally {
      recovering = false
    }
    if (stopped || next === null) return
    accept(next)
    if (openStream) {
      listen()
    } else {
      consecutiveFailures = 0
      schedule(() => { void recover() }, pollMs)
    }
  }

  void recover()
  return { stop }
}
