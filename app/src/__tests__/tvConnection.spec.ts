import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { LaneState } from '../api'
import { connectLaneTv, STREAM_CLOSED, type TvProblem, type TvStreamSource } from '../tvConnection'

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

const sampleState = (group: string | null = 'League Night'): LaneState => ({
  lane_id: 'red-1',
  lane_label: 'Red · Lane 1',
  arena_name: 'Red',
  arena_color: '#dc2626',
  arena_text_color: '#ffffff',
  venue: 'Baltimore',
  group,
  live: null,
  next: null,
})

class HttpError extends Error {
  status: number
  constructor(status: number) {
    super(`HTTP ${status}`)
    this.status = status
  }
}

const isNotFound = (e: unknown) => e instanceof HttpError && e.status === 404
const last = <T>(items: T[]): T | undefined => items[items.length - 1]

describe('connectLaneTv', () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('marks an unknown TV link on initial 404 without opening a stream', async () => {
    const problems: TvProblem[] = []
    const openStream = vi.fn()

    connectLaneTv({
      fetchState: async () => { throw new HttpError(404) },
      openStream,
      isNotFound,
      onState: vi.fn(),
      onProblem: p => problems.push(p),
    })

    await vi.advanceTimersByTimeAsync(0)
    expect(problems).toEqual(['unknown'])
    expect(openStream).not.toHaveBeenCalled()
  })

  it('transitions to replaced when a disconnected stream reconnects into a 404', async () => {
    const sources: FakeEventSource[] = []
    const states: LaneState[] = []
    const problems: TvProblem[] = []
    const fetchState = vi.fn<() => Promise<LaneState>>()
      .mockResolvedValueOnce(sampleState())
      .mockRejectedValueOnce(new HttpError(404))

    connectLaneTv({
      fetchState,
      openStream: () => {
        const s = new FakeEventSource()
        sources.push(s)
        return s
      },
      isNotFound,
      onState: s => states.push(s),
      onProblem: p => problems.push(p),
    })

    await vi.advanceTimersByTimeAsync(0)
    expect(sources).toHaveLength(1)
    expect(problems).toEqual([null])

    // Link was replaced while the Lane TV was disconnected: stream returns 404 -> CLOSED
    sources[0]!.failClosed()
    await vi.advanceTimersByTimeAsync(0)

    expect(sources[0]!.closed).toBe(true)
    expect(problems).toEqual([null, 'offline', 'replaced'])
    expect(sources).toHaveLength(1)
  })

  it('recovers and reopens the stream with backoff after a 5xx response closes EventSource', async () => {
    const sources: FakeEventSource[] = []
    const states: LaneState[] = []
    const problems: TvProblem[] = []
    const fetchState = vi.fn<() => Promise<LaneState>>()
      .mockResolvedValueOnce(sampleState('Event A'))
      .mockRejectedValueOnce(new HttpError(502))
      .mockResolvedValueOnce(sampleState('Event B'))

    const conn = connectLaneTv({
      fetchState,
      openStream: () => {
        const s = new FakeEventSource()
        sources.push(s)
        return s
      },
      isNotFound,
      onState: s => states.push(s),
      onProblem: p => problems.push(p),
      pollMs: 3000,
    })

    await vi.advanceTimersByTimeAsync(0)
    expect(sources).toHaveLength(1)

    // Proxy answers 502 while API container restarts -> CLOSED #1 + failed probe #2 -> 6s backoff
    sources[0]!.failClosed()
    await vi.advanceTimersByTimeAsync(0)
    expect(last(problems)).toBe('offline')
    expect(sources).toHaveLength(1)

    await vi.advanceTimersByTimeAsync(5999)
    expect(sources).toHaveLength(1)

    await vi.advanceTimersByTimeAsync(1)
    expect(sources).toHaveLength(2)
    expect(last(problems)).toBeNull()
    expect(last(states)?.group).toBe('Event B')

    conn.stop()
    expect(sources[1]!.closed).toBe(true)
  })

  it('backs off exponentially instead of tight-looping when fetchState succeeds but the stream keeps closing', async () => {
    const sources: FakeEventSource[] = []
    const fetchState = vi.fn<() => Promise<LaneState>>().mockResolvedValue(sampleState())

    connectLaneTv({
      fetchState,
      openStream: () => {
        const s = new FakeEventSource()
        sources.push(s)
        return s
      },
      isNotFound,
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

    // Second CLOSED (no message ever arrived) backs off by 6s (pollMs * 2^1), not 0ms
    sources[1]!.failClosed()
    await vi.advanceTimersByTimeAsync(5999)
    expect(sources).toHaveLength(2)
    await vi.advanceTimersByTimeAsync(1)
    expect(sources).toHaveLength(3)

    // Third CLOSED backs off by 12s (pollMs * 2^2)
    sources[2]!.failClosed()
    await vi.advanceTimersByTimeAsync(11999)
    expect(sources).toHaveLength(3)
    await vi.advanceTimersByTimeAsync(1)
    expect(sources).toHaveLength(4)

    // Fourth CLOSED backs off by 24s (pollMs * 2^3)
    sources[3]!.failClosed()
    await vi.advanceTimersByTimeAsync(24000)
    expect(sources).toHaveLength(5)

    // Fifth CLOSED hits the 30s cap (pollMs * 10)
    sources[4]!.failClosed()
    await vi.advanceTimersByTimeAsync(29999)
    expect(sources).toHaveLength(5)
    await vi.advanceTimersByTimeAsync(1)
    expect(sources).toHaveLength(6)

    // Once a live SSE message arrives, the failure counter resets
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
      isNotFound,
      onState: vi.fn(),
      onProblem: p => problems.push(p),
    })

    await vi.advanceTimersByTimeAsync(0)
    sources[0]!.emitGone()
    expect(sources[0]!.closed).toBe(true)
    expect(last(problems)).toBe('replaced')

    // Polling fallback (openStream omitted) stops polling if the link later 404s
    const pollProblems: TvProblem[] = []
    const pollFetch = vi.fn<() => Promise<LaneState>>()
      .mockResolvedValueOnce(sampleState('Poll 1'))
      .mockRejectedValueOnce(new HttpError(404))

    connectLaneTv({
      fetchState: pollFetch,
      isNotFound,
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
      isNotFound,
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
