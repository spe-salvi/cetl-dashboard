import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { vi } from 'vitest'
import CacheStats, { namespaceMeta } from './CacheStats.jsx'

/** Build a minimal fetch Response stand-in. */
function jsonResponse(body, ok = true) {
  return { ok, json: async () => body }
}

const STATS = {
  hits: 1234,
  misses: 5,
  namespaces: {
    courses: { total: 4, valid: 3, expired: 1 },
    users:   { total: 0, valid: 0, expired: 0 },
    'tool:custom': { total: 2, valid: 2, expired: 0 },
  },
}

describe('CacheStats', () => {
  /** Loads /api/cache/stats and shows totals plus one card per namespace. */
  it('renders hit/miss totals and a card per namespace', async () => {
    global.fetch = vi.fn().mockResolvedValue(jsonResponse(STATS))
    render(<CacheStats />)

    expect(screen.getByText(/loading cache stats/i)).toBeInTheDocument()
    expect(await screen.findByText('Courses')).toBeInTheDocument()
    expect(fetch).toHaveBeenCalledWith('/api/cache/stats')
    expect(screen.getByText((1234).toLocaleString())).toBeInTheDocument()
    expect(screen.getByText('Users')).toBeInTheDocument()
    expect(screen.getByText('75% valid')).toBeInTheDocument()
  })

  /** A namespace without a friendly label gets a readable version of its raw name. */
  it('shows unknown namespaces by a readable name, with the raw one on hover', async () => {
    global.fetch = vi.fn().mockResolvedValue(jsonResponse(STATS))
    render(<CacheStats />)
    const label = await screen.findByText('Custom')
    expect(label).toHaveAttribute('title', 'tool:custom')
    expect(screen.getByText('Tool')).toBeInTheDocument()
    // Known namespaces keep their TTL badge; the unlabelled one has none.
    expect(screen.getAllByText(/^TTL:/)).toHaveLength(2)
  })

  /** The Accommodations Audit's LTI ID cache has its own label and no raw key on the card. */
  it('labels the New Quiz LTI ID cache', async () => {
    global.fetch = vi.fn().mockResolvedValue(jsonResponse({
      hits: 0, misses: 0,
      namespaces: { 'accommodations_audit:lti_ids': { total: 2388, valid: 2388, expired: 0 } },
    }))
    render(<CacheStats />)
    expect(await screen.findByText('New Quiz LTI IDs')).toBeInTheDocument()
    expect(screen.getByText('Accommodations Audit')).toBeInTheDocument()
    expect(screen.getByText('TTL: Permanent')).toBeInTheDocument()
    expect(screen.queryByText('accommodations_audit:lti_ids')).not.toBeInTheDocument()
  })

  it('namespaceMeta humanizes unknown names', () => {
    expect(namespaceMeta('some_tool:report_files')).toEqual({ label: 'Report files', tool: 'Some tool', ttl: '' })
    expect(namespaceMeta('enrollments')).toEqual({ label: 'Enrollments', ttl: '' })
    expect(namespaceMeta('courses').label).toBe('Courses')
  })

  /** An empty namespace can't be invalidated. */
  it('disables Invalidate for a namespace with no entries', async () => {
    global.fetch = vi.fn().mockResolvedValue(jsonResponse(STATS))
    render(<CacheStats />)
    await screen.findByText('Users')

    const buttons = screen.getAllByRole('button', { name: 'Invalidate' })
    // Card order follows the namespaces object: courses, users, tool:custom.
    expect(buttons[0]).toBeEnabled()
    expect(buttons[1]).toBeDisabled()
  })

  /** Clicking Invalidate POSTs to the namespace endpoint, flashes the count, and reloads stats. */
  it('invalidates a namespace and reloads', async () => {
    global.fetch = vi.fn()
      .mockResolvedValueOnce(jsonResponse(STATS))
      .mockResolvedValueOnce(jsonResponse({ namespace: 'courses', invalidated: 4 }))
      .mockResolvedValueOnce(jsonResponse(STATS))
    render(<CacheStats />)
    await screen.findByText('Courses')

    await userEvent.click(screen.getAllByRole('button', { name: 'Invalidate' })[0])

    expect(fetch).toHaveBeenCalledWith('/api/cache/invalidate/courses', { method: 'POST' })
    expect(await screen.findByText('Invalidated 4 entries in Courses.')).toBeInTheDocument()
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(3))
  })

  /** A non-OK stats response shows an error instead of the cards. */
  it('shows an error when stats fail to load', async () => {
    global.fetch = vi.fn().mockResolvedValue(jsonResponse({}, false))
    render(<CacheStats />)
    expect(await screen.findByText('Failed to load cache stats')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Invalidate' })).not.toBeInTheDocument()
  })

  /** After a failed load, Retry fetches again and shows the stats once they arrive. */
  it('recovers from an error via Retry', async () => {
    global.fetch = vi.fn()
      .mockResolvedValueOnce(jsonResponse({}, false))
      .mockResolvedValueOnce(jsonResponse(STATS))
    render(<CacheStats />)
    await screen.findByText('Failed to load cache stats')

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Courses')).toBeInTheDocument()
  })

  /** A failed invalidate shows the error with a Retry button instead of losing the panel for good. */
  it('shows a retryable error when invalidation fails', async () => {
    global.fetch = vi.fn()
      .mockResolvedValueOnce(jsonResponse(STATS))
      .mockResolvedValueOnce(jsonResponse({}, false))
    render(<CacheStats />)
    await screen.findByText('Courses')

    await userEvent.click(screen.getAllByRole('button', { name: 'Invalidate' })[0])
    expect(await screen.findByText('Failed to invalidate')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })

  /** A network failure (fetch rejects) is shown as an error, not a crash. */
  it('shows an error when the request throws', async () => {
    global.fetch = vi.fn().mockRejectedValue(new Error('Network down'))
    render(<CacheStats />)
    expect(await screen.findByText('Network down')).toBeInTheDocument()
  })

  /** The Refresh button fetches the stats again. */
  it('refreshes on demand', async () => {
    global.fetch = vi.fn().mockResolvedValue(jsonResponse(STATS))
    render(<CacheStats />)
    await screen.findByText('Courses')

    await userEvent.click(screen.getByRole('button', { name: /refresh/i }))
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2))
  })

  /** Without permission to clear the cache (non-admins, once enforced), the figures show but no Invalidate buttons. */
  it('hides Invalidate when the person may not clear the cache', async () => {
    global.fetch = vi.fn().mockResolvedValue(jsonResponse(STATS))
    render(<CacheStats canInvalidate={false} />)
    expect(await screen.findByText('Courses')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Invalidate' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /refresh/i })).toBeInTheDocument()
  })
})
