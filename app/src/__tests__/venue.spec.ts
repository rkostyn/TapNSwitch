import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { VenueLayout } from '../api'

const getVenue = vi.fn<() => Promise<VenueLayout>>()
const getFloor = vi.fn()
let signedIn = false
vi.mock('../api', () => ({ getVenue: () => getVenue(), getFloor: () => getFloor(), isSignedIn: () => signedIn }))

const layout: VenueLayout = {
  venue: 'Baltimore Urban Axes',
  arenas: [
    { arena_id: 'red', name: 'Red', color: '#dc2626', text_color: '#ffffff', lanes: [{ lane_id: 'red-1', label: 'Lane 1' }, { lane_id: 'red-2', label: 'Lane 2' }] },
    { arena_id: 'white', name: 'White', color: '#e5e7eb', text_color: '#111827', lanes: [{ lane_id: 'white-1', label: 'Lane 1' }] },
  ],
}

// Fresh module (and store) per test
async function load() {
  vi.resetModules()
  return import('../venue')
}

describe('venue store', () => {
  beforeEach(() => {
    getVenue.mockReset()
    getFloor.mockReset()
    signedIn = false
    vi.spyOn(console, 'error').mockImplementation(() => {})
  })

  it('falls back to raw ids before the layout loads', async () => {
    const v = await load()
    expect(v.arenaById('red')).toBeUndefined()
    expect(v.arenaLabel(['red', 'blue'])).toBe('red / blue')
    expect(v.laneLabel('red-1')).toBe('red-1')
    expect(v.laneLabel(null)).toBe('')
    expect(v.arenaLabel([])).toBe('')
  })

  it('labels arenas and lanes once loaded', async () => {
    getVenue.mockResolvedValue(layout)
    const v = await load()
    await v.loadVenue()
    expect(v.venue.name).toBe('Baltimore Urban Axes')
    expect(v.arenaById('white')?.color).toBe('#e5e7eb')
    expect(v.arenaLabel(['red', 'white', 'mystery'])).toBe('Red / White / mystery')
    expect(v.laneLabel('red-2')).toBe('Red · Lane 2')
    // Lanes are the floor's own: one not on it (removed) shows its id
    expect(v.laneLabel('white-3')).toBe('white-3')
    expect(v.laneLabel('nowhere-1')).toBe('nowhere-1')
  })

  it('logs a failed load, keeps raw ids, and can retry', async () => {
    getVenue.mockRejectedValueOnce(new Error('404'))
    const v = await load()
    await expect(v.loadVenue()).resolves.toBeUndefined()
    expect(console.error).toHaveBeenCalled()
    expect(v.arenaLabel(['red'])).toBe('red')

    getVenue.mockResolvedValue(layout)
    await v.loadVenue()
    expect(v.arenaLabel(['red'])).toBe('Red')
  })

  it('loads only once', async () => {
    getVenue.mockResolvedValue(layout)
    const v = await load()
    await Promise.all([v.loadVenue(), v.loadVenue()])
    await v.loadVenue()
    expect(getVenue).toHaveBeenCalledTimes(1)
  })

  it('uses the account floor when signed in, and reloads it', async () => {
    signedIn = true
    getFloor.mockResolvedValue({
      venue_name: 'Durham Urban Axes',
      arenas: [{ arena_id: 'axe-pit', name: 'Axe Pit', color: '#fde047', text_color: '#111827', lanes: [{ lane_id: 'axe-pit-1', label: 'Lane 1', lane_uuid: 'u' }] }],
    })
    const v = await load()
    await v.loadVenue()
    expect(getVenue).not.toHaveBeenCalled()
    expect(v.venue.name).toBe('Durham Urban Axes')
    expect(v.laneLabel('axe-pit-1')).toBe('Axe Pit · Lane 1')

    signedIn = false
    getVenue.mockResolvedValue(layout)
    await v.reloadVenue()
    expect(v.venue.name).toBe('Baltimore Urban Axes')
  })
})
