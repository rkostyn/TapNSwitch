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
export const DEFAULT_PROBE_TIMEOUT_MS = 10_000
const MAX_BACKOFF_MULTIPLIER = 4

/** Whether a failed Lane TV request was answered with the API's own retired-link 404. */
export function isUnknownTvLink(error: unknown): boolean {
  if (!error || typeof error !== 'object' || !('response' in error)) return false
  const response = (error as { response?: { status?: unknown; data?: unknown } }).response
  if (!response || response.status !== 404) return false
  const data = response.data
  return !!data && typeof data === 'object' && 'detail' in data && (data as { detail?: unknown }).detail === 'Unknown TV link'
}

export interface TvConnectionOptions {
  fetchState: (signal?: AbortSignal) => Promise<LaneState>
  openStream?: () => TvStreamSource
  isNotFound: (error: unknown) => boolean
  onState: (state: LaneState) => void
  onProblem: (problem: TvProblem) => void
  pollMs?: number
  probeTimeoutMs?: number
}

export interface TvConnection {
  stop(): void
}

/**
 * Keep a Lane TV connected to its Lane state over server-sent events (or polling
 * where EventSource is unavailable). When a reconnect receives a non-200 HTTP
 * response (404 after link replacement, or 5xx while the API restarts), the
 * browser closes EventSource permanently; we probe `fetchState` with a timeout to
 * distinguish a retired link (terminal) from a transient outage, backing off
 * (`3s -> 6s -> 12s` by default) until the stream delivers an event again.
 */
export function connectLaneTv(options: TvConnectionOptions): TvConnection {
  const {
    fetchState,
    openStream,
    isNotFound,
    onState,
    onProblem,
    pollMs = 3000,
    probeTimeoutMs = DEFAULT_PROBE_TIMEOUT_MS,
  } = options

  let stopped = false
  let hasLoaded = false
  let recovering = false
  let probedOnClose = false
  let consecutiveFailures = 0
  let source: TvStreamSource | null = null
  let retryTimer: ReturnType<typeof setTimeout> | null = null
  let abortActiveProbe: (() => void) | null = null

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
    if (abortActiveProbe !== null) {
      const abort = abortActiveProbe
      abortActiveProbe = null
      abort()
    }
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

  function probeState(): Promise<LaneState> {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | null = null
    let settled = false
    return new Promise<LaneState>((resolve, reject) => {
      const abortThisProbe = () => {
        finish(() => {
          controller.abort()
          reject(new Error('Lane TV probe stopped'))
        })
      }
      const finish = (complete: () => void) => {
        if (settled) return
        settled = true
        if (timer !== null) {
          clearTimeout(timer)
          timer = null
        }
        if (abortActiveProbe === abortThisProbe) {
          abortActiveProbe = null
        }
        complete()
      }
      abortActiveProbe = abortThisProbe
      timer = setTimeout(() => {
        finish(() => {
          controller.abort()
          reject(new Error(`Lane TV probe timed out after ${probeTimeoutMs}ms`))
        })
      }, probeTimeoutMs)
      Promise.resolve().then(() => fetchState(controller.signal)).then(
        value => finish(() => resolve(value)),
        err => finish(() => reject(err)),
      )
    })
  }

  function listen() {
    if (stopped || !openStream) return
    closeSource()
    const current = openStream()
    source = current

    current.addEventListener('message', event => {
      if (stopped || source !== current) return
      consecutiveFailures = 0
      probedOnClose = false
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
        // First CLOSED after a live stream probes immediately so a replaced link
        // (404) shows at once; repeated CLOSED errors back off (3s -> 6s -> 12s).
        if (!probedOnClose) {
          probedOnClose = true
          void recover()
        } else {
          consecutiveFailures++
          schedule(() => { void recover() }, backoffMs())
        }
      }
    })
  }

  async function recover() {
    if (stopped || recovering) return
    recovering = true
    clearTimer()
    let next: LaneState | null = null
    let failedError: unknown = null
    let hadError = false
    try {
      next = await probeState()
    } catch (error) {
      hadError = true
      failedError = error
    } finally {
      recovering = false
    }
    if (stopped) return
    if (hadError) {
      if (isNotFound(failedError)) {
        retireLink()
      } else {
        consecutiveFailures++
        onProblem('offline')
        schedule(() => { void recover() }, backoffMs())
      }
      return
    }
    if (next === null) return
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
