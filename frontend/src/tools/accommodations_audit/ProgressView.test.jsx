import { render, screen, fireEvent } from '@testing-library/react'
import ProgressView, { summarizeMetrics } from './ProgressView.jsx'

const PROGRESS = { completed: 3, total: 12, pct: 25, desc: 'Auditing (new)' }

/** A metrics snapshot in the shape RunMetrics.snapshot() produces on the backend. */
const SNAPSHOT = {
  started_at: '2026-10-01T12:00:00+00:00',
  elapsed_seconds: 125.4,
  counters: { row_count: 1234, audit_elapsed: 100, enrich_elapsed: 20 },
  providers: {
    persistent_cache: { hits: 30, misses: 10 },
    canvas: { request_count: 456, error_count: 0 },
    request_cache: { hits: 1, misses: 2 },
  },
}

describe('summarizeMetrics', () => {
  it('reads rows, time, API calls and cache rate from the backend snapshot', () => {
    expect(summarizeMetrics(SNAPSHOT)).toEqual({
      rowCount: 1234, elapsed: 125.4, apiCalls: 456, apiErrors: 0, cacheRate: 75,
    })
  })

  it('falls back to zeros for a missing or partial snapshot', () => {
    expect(summarizeMetrics(null)).toEqual({
      rowCount: 0, elapsed: 0, apiCalls: 0, apiErrors: 0, cacheRate: 0,
    })
  })
})

describe('ProgressView', () => {
  it('shows the running phase, description and step counts', () => {
    render(<ProgressView progress={PROGRESS} phase="auditing" metrics={null} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Auditing…')).toBeInTheDocument()
    expect(screen.getByText('Auditing (new)')).toBeInTheDocument()
    expect(screen.getByText('3 / 12')).toBeInTheDocument()
    expect(screen.getByText('25%')).toBeInTheDocument()
  })

  it('shows the enriching phase label', () => {
    render(<ProgressView progress={PROGRESS} phase="enriching" metrics={null} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Enriching…')).toBeInTheDocument()
  })

  it('shows the completed summary from real backend metrics', () => {
    render(<ProgressView progress={{ ...PROGRESS, pct: 100 }} phase="" metrics={SNAPSHOT} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Audit complete')).toBeInTheDocument()
    expect(screen.getByText((1234).toLocaleString())).toBeInTheDocument()
    expect(screen.getByText('2m 5s')).toBeInTheDocument()
    expect(screen.getByText('456')).toBeInTheDocument()
    expect(screen.getByText('75%')).toBeInTheDocument()
    expect(screen.queryByText('API errors')).not.toBeInTheDocument()
  })

  it('adds an API errors pill only when Canvas calls failed', () => {
    const metrics = { ...SNAPSHOT, providers: { ...SNAPSHOT.providers, canvas: { request_count: 5, error_count: 2 } } }
    render(<ProgressView progress={PROGRESS} phase="" metrics={metrics} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('API errors')).toBeInTheDocument()
  })

  it('replaces everything with the error and a start-over button on failure', () => {
    const onReset = vi.fn()
    render(<ProgressView progress={PROGRESS} phase="" metrics={null} error="Audit cancelled." onReset={onReset} />)
    expect(screen.getByText('Audit failed')).toBeInTheDocument()
    expect(screen.getByText('Audit cancelled.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Start over/ }))
    expect(onReset).toHaveBeenCalled()
  })
})
