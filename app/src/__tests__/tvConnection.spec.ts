import { AxiosError, AxiosHeaders } from 'axios'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { LaneState } from '../api'
import {
  connectLaneTv,
  DEFAULT_PROBE_TIMEOUT_MS,
  isUnknownTvLink,
  STREAM_CLOSED,
  type TvProblem,
  type TvStreamSource,
} from '../tvConnection'

class FakeEventSource implements TvStreamSource {
  readyState = 1
  closed = false
  private listeners = new Map<string, EventListener[]>()

  addEventListener(type: string, listener: EventListener) {
    const list = this.listeners.get(type) ?? []
    list.push(listener)
    this.listeners.set(type, list)
  }

  private emit(type: string, event: unknown = {}) {
    for (const fn of this.listeners.get(type) ?? []) fn(event as Event)
  }

  emitGone() {
    this.emit('gone')
  }

  emitMessage(state: LaneState) {
    this.emit('message', { data: JSON.stringify(state) })
  }

  failTransiently() {
    this.readyState = 0
    this.emit('error')
  }

  failClosed() {
    this.readyState = STREAM_CLOSED
    this.emit('error')
  }

  close() {
    this.closed = true
    this.readyState = STREAM_CLOSED
  }
}

const sampleState = (eventName: string | null = 'League Night'): LaneState => ({
  lane_id: 'red-1',
  lane_label: 'Red · Lane 1',
  arena_name: 'Red',
  arena_color: '#dc2626',
  arena_text_color: '#ffffff',
  venue: 'Baltimore',
  group: eventName,
  live: null,
  next: null,
})

function makeAxiosStatusError(status: number, data: unknown): AxiosError {
  const headers = new AxiosHeaders()
  const config = { headers }
  return new AxiosError(
    `Request failed with status code ${status}`,
    AxiosError.ERR_BAD_REQUEST,
    config,
    {},
    { data, status, statusText: String(status), headers, config },
  )
}

const apiUnknownLinkError = () => makeAxiosStatusError(404, { detail: 'Unknown TV link' })
const proxyNotFoundError = () => makeAxiosStatusError(404, 'Not Found')
const badGatewayError = () => makeAxiosStatusError(502, 'Bad Gateway')
const last = <T>(items: T[]): T | undefined => items[items.length - 1]

describe('connectLaneTv', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('marks an unknown TV link on initial API 404 without opening a stream', async () => {
    const problems: TvProblem[] = []
    const openStream = vi.fn()

    connectLaneTv({
      fetchState: async () => { throw apiUnknownLinkError() },
      openStream,
      isNotFound: isUnknownTvLink,
      onState: vi.fn(),
      onProblem: p => problems.push(p),
    })

    await vi.advanceTimersByTimeAsync(0)
    expect(problems).toEqual(['unknown'])
    expect(openStream).not.toHaveBeenCalled()
  })

  it('retires on API Unknown TV link 404, but retries a generic proxy 404 during an API restart', async () => {
    const sources: FakeEventSource[] = []
    const states: LaneState[] = []
    const problems: TvProblem[] = []
    const fetchState = vi.fn<() => Promise<LaneState>>()
      .mockResolvedValueOnce(sampleState('Event A'))
      .mockRejectedValueOnce(proxyNotFoundError())
      .mockResolvedValueOnce(sampleState('Event B'))
      .mockRejectedValueOnce(apiUnknownLinkError())

    connectLaneTv({
      fetchState,
      openStream: () => {
        const s = new FakeEventSource()
        sources.push(s)
        return s
      },
      isNotFound: isUnknownTvLink,
      onState: s => states.push(s),
      onProblem: p => problems.push(p),
      pollMs: 3000,
    })

    await vi.advanceTimersByTimeAsync(0)
    expect(sources).toHaveLength(1)
    expect(problems).toEqual([null])

    // Generic proxy 404 (no API "Unknown TV link" detail) retries after 3s instead of retiring the Lane TV
    sources[0]!.failClosed()
    await vi.advanceTimersByTimeAsync(0)
    expect(last(problems)).toBe('offline')
    expect(sources).toHaveLength(1)

    await vi.advanceTimersByTimeAsync(3000)
    expect(sources).toHaveLength(2)
    expect(last(problems)).toBeNull()
    expect(last(states)?.group).toBe('Event B')

    // Deliver a live message, then replace the link: API answers 404 with detail "Unknown TV link"
    sources[1]!.emitMessage(sampleState('Event B'))
    sources[1]!.failClosed()
    await vi.advanceTimersByTimeAsync(0)

    expect(sources[1]!.closed).toBe(true)
    expect(last(problems)).toBe('replaced')
    expect(sources).toHaveLength(2)
  })

  it('recovers and reopens the stream with 3s -> 6s -> 12s backoff after 5xx responses close EventSource', async () => {
    const sources: FakeEventSource[] = []
    const states: LaneState[] = []
    const problems: TvProblem[] = []
    const fetchState = vi.fn<() => Promise<LaneState>>()
      .mockResolvedValueOnce(sampleState('Event A'))
      .mockRejectedValueOnce(badGatewayError())
      .mockRejectedValueOnce(badGatewayError())
      .mockRejectedValueOnce(badGatewayError())
      .mockResolvedValueOnce(sampleState('Event B'))

    const conn = connectLaneTv({
      fetchState,
      openStream: () => {
        const s = new FakeEventSource()
        sources.push(s)
        return s
      },
      isNotFound: isUnknownTvLink,
      onState: s => states.push(s),
      onProblem: p => problems.push(p),
      pollMs: 3000,
    })

    await vi.advanceTimersByTimeAsync(0)
    expect(sources).toHaveLength(1)

    // Stream closes -> immediate probe fails (502 #1) -> first retry waits 3s
    sources[0]!.failClosed()
    await vi.advanceTimersByTimeAsync(0)
    expect(last(problems)).toBe('offline')
    expect(fetchState).toHaveBeenCalledTimes(2)

    await vi.advanceTimersByTimeAsync(2999)
    expect(fetchState).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(1)
    // 502 #2 -> second retry waits 6s
    expect(fetchState).toHaveBeenCalledTimes(3)

    await vi.advanceTimersByTimeAsync(5999)
    expect(fetchState).toHaveBeenCalledTimes(3)
    await vi.advanceTimersByTimeAsync(1)
    // 502 #3 -> third retry hits 12s cap
    expect(fetchState).toHaveBeenCalledTimes(4)

    await vi.advanceTimersByTimeAsync(11999)
    expect(sources).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(sources).toHaveLength(2)
    expect(last(problems)).toBeNull()
    expect(last(states)?.group).toBe('Event B')

    conn.stop()
    expect(sources[1]!.closed).toBe(true)
  })

  it('times out a probe that never resolves, aborts its signal, and backs off to retry (SSE and polling)', async () => {
    const sources: FakeEventSource[] = []
    const states: LaneState[] = []
    const problems: TvProblem[] = []
    const signals: AbortSignal[] = []
    let call = 0

    const conn = connectLaneTv({
      fetchState: (signal) => {
        if (signal) signals.push(signal)
        call++
        if (call === 1) return Promise.resolve(sampleState('Before Hang'))
        if (call === 2) return new Promise<LaneState>(() => {}) // never resolves
        return Promise.resolve(sampleState('After Hang'))
      },
      openStream: () => {
        const s = new FakeEventSource()
        sources.push(s)
        return s
      },
      isNotFound: isUnknownTvLink,
      onState: s => states.push(s),
      onProblem: p => problems.push(p),
      pollMs: 3000,
    })

    await vi.advanceTimersByTimeAsync(0)
    expect(sources).toHaveLength(1)

    // Stream closes; immediate probe (#2) hangs forever
    sources[0]!.failClosed()
    await vi.advanceTimersByTimeAsync(DEFAULT_PROBE_TIMEOUT_MS - 1)
    expect(call).toBe(2)
    expect(signals[1]?.aborted).toBe(false)

    // At 10s the hung probe times out, aborts its AbortSignal, and schedules a 3s retry
    await vi.advanceTimersByTimeAsync(1)
    expect(signals[1]?.aborted).toBe(true)
    expect(last(problems)).toBe('offline')

    await vi.advanceTimersByTimeAsync(2999)
    expect(call).toBe(2)
    await vi.advanceTimersByTimeAsync(1)
    expect(call).toBe(3)
    expect(sources).toHaveLength(2)
    expect(last(problems)).toBeNull()
    expect(last(states)?.group).toBe('After Hang')
    conn.stop()

    // Polling fallback (openStream omitted) also recovers after a hung poll never resolves
    const pollStates: LaneState[] = []
    const pollProblems: TvProblem[] = []
    let pollCall = 0
    const pollConn = connectLaneTv({
      fetchState: () => {
        pollCall++
        if (pollCall === 1) return Promise.resolve(sampleState('Poll 1'))
        if (pollCall === 2) return new Promise<LaneState>(() => {}) // never resolves
        return Promise.resolve(sampleState('Poll 3'))
      },
      isNotFound: isUnknownTvLink,
      onState: s => pollStates.push(s),
      onProblem: p => pollProblems.push(p),
      pollMs: 3000,
      probeTimeoutMs: 10_000,
    })

    await vi.advanceTimersByTimeAsync(0)
    expect(pollCall).toBe(1)

    // Next poll fires at 3s and hangs for 10s, then retries 3s later
    await vi.advanceTimersByTimeAsync(3000)
    expect(pollCall).toBe(2)
    await vi.advanceTimersByTimeAsync(10_000)
    expect(last(pollProblems)).toBe('offline')
    await vi.advanceTimersByTimeAsync(3000)
    expect(pollCall).toBe(3)
    expect(last(pollProblems)).toBeNull()
    expect(last(pollStates)?.group).toBe('Poll 3')
    pollConn.stop()

    // Stopping while a never-resolving probe is in flight clears its timeout immediately,
    // even if an earlier timed-out probe settles late while the newer probe is active
    const raceSignals: AbortSignal[] = []
    let resolveFirstLate: ((s: LaneState) => void) | null = null
    const raceConn = connectLaneTv({
      fetchState: (signal) => {
        if (signal) raceSignals.push(signal)
        if (raceSignals.length === 1) {
          return new Promise<LaneState>(r => { resolveFirstLate = r })
        }
        return new Promise<LaneState>(() => {})
      },
      isNotFound: isUnknownTvLink,
      onState: vi.fn(),
      onProblem: vi.fn(),
      pollMs: 3000,
    })
    await vi.advanceTimersByTimeAsync(DEFAULT_PROBE_TIMEOUT_MS)
    await vi.advanceTimersByTimeAsync(3000)
    expect(raceSignals).toHaveLength(2)
    resolveFirstLate!(sampleState('Stale'))
    await vi.advanceTimersByTimeAsync(0)
    raceConn.stop()
    expect(raceSignals[1]?.aborted).toBe(true)
    expect(vi.getTimerCount()).toBe(0)
  })

  it('backs off 3s -> 6s -> 12s (capped) instead of tight-looping when fetchState succeeds but the stream keeps closing', async () => {
    const sources: FakeEventSource[] = []
    const fetchState = vi.fn<() => Promise<LaneState>>().mockResolvedValue(sampleState())

    connectLaneTv({
      fetchState,
      openStream: () => {
        const s = new FakeEventSource()
        sources.push(s)
        return s
      },
      isNotFound: isUnknownTvLink,
      onState: vi.fn(),
      onProblem: vi.fn(),
      pollMs: 3000,
    })

    await vi.advanceTimersByTimeAsync(0)
    expect(sources).toHaveLength(1)

    // First CLOSED probes immediately in case the link was replaced (404)
    sources[0]!.failClosed()
    await vi.advanceTimersByTimeAsync(0)
    expect(sources).toHaveLength(2)

    // Second CLOSED (no message ever arrived) backs off by 3s
    sources[1]!.failClosed()
    await vi.advanceTimersByTimeAsync(2999)
    expect(sources).toHaveLength(2)
    await vi.advanceTimersByTimeAsync(1)
    expect(sources).toHaveLength(3)

    // Third CLOSED backs off by 6s
    sources[2]!.failClosed()
    await vi.advanceTimersByTimeAsync(5999)
    expect(sources).toHaveLength(3)
    await vi.advanceTimersByTimeAsync(1)
    expect(sources).toHaveLength(4)

    // Fourth CLOSED hits the 12s cap (pollMs * 4)
    sources[3]!.failClosed()
    await vi.advanceTimersByTimeAsync(11999)
    expect(sources).toHaveLength(4)
    await vi.advanceTimersByTimeAsync(1)
    expect(sources).toHaveLength(5)

    // Fifth CLOSED stays at the 12s cap
    sources[4]!.failClosed()
    await vi.advanceTimersByTimeAsync(11999)
    expect(sources).toHaveLength(5)
    await vi.advanceTimersByTimeAsync(1)
    expect(sources).toHaveLength(6)

    // Once a live SSE message arrives, both failure state and immediate-probe state reset
    sources[5]!.emitMessage(sampleState('Recovered'))
    sources[5]!.failClosed()
    await vi.advanceTimersByTimeAsync(0)
    expect(sources).toHaveLength(7)
  })

  it('retires on server gone event and falls back to polling when EventSource is unavailable', async () => {
    const sources: FakeEventSource[] = []
    const problems: TvProblem[] = []
    const fetchState = vi.fn<() => Promise<LaneState>>().mockResolvedValue(sampleState())

    connectLaneTv({
      fetchState,
      openStream: () => {
        const s = new FakeEventSource()
        sources.push(s)
        return s
      },
      isNotFound: isUnknownTvLink,
      onState: vi.fn(),
      onProblem: p => problems.push(p),
    })

    await vi.advanceTimersByTimeAsync(0)
    sources[0]!.emitGone()
    expect(sources[0]!.closed).toBe(true)
    expect(last(problems)).toBe('replaced')

    // Polling fallback (openStream omitted) stops polling if the link later 404s from the API
    const pollProblems: TvProblem[] = []
    const pollFetch = vi.fn<() => Promise<LaneState>>()
      .mockResolvedValueOnce(sampleState('Poll 1'))
      .mockRejectedValueOnce(apiUnknownLinkError())

    connectLaneTv({
      fetchState: pollFetch,
      isNotFound: isUnknownTvLink,
      onState: vi.fn(),
      onProblem: p => pollProblems.push(p),
      pollMs: 3000,
    })

    await vi.advanceTimersByTimeAsync(0)
    expect(pollProblems).toEqual([null])
    await vi.advanceTimersByTimeAsync(3000)
    expect(pollProblems).toEqual([null, 'replaced'])
    await vi.advanceTimersByTimeAsync(9000)
    expect(pollFetch).toHaveBeenCalledTimes(2)
  })

  it('lets native EventSource retry when readyState stays CONNECTING', async () => {
    const sources: FakeEventSource[] = []
    const problems: TvProblem[] = []
    const fetchState = vi.fn<() => Promise<LaneState>>().mockResolvedValue(sampleState())

    connectLaneTv({
      fetchState,
      openStream: () => {
        const s = new FakeEventSource()
        sources.push(s)
        return s
      },
      isNotFound: isUnknownTvLink,
      onState: vi.fn(),
      onProblem: p => problems.push(p),
    })

    await vi.advanceTimersByTimeAsync(0)
    sources[0]!.failTransiently()
    await vi.advanceTimersByTimeAsync(5000)

    expect(fetchState).toHaveBeenCalledTimes(1)
    expect(sources).toHaveLength(1)
    expect(last(problems)).toBe('offline')

    sources[0]!.emitMessage(sampleState('Recovered'))
    expect(last(problems)).toBeNull()
  })
})
