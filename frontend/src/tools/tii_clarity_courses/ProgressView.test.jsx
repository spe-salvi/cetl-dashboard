import { render, screen, fireEvent } from '@testing-library/react'
import ProgressView from './ProgressView.jsx'

const STATS = { terms_scanned: 14, courses_found: 1234, assignments_found: 7, terms_failed: [], courses_failed: [] }

describe('ProgressView', () => {
  /** While listing terms, the phase label and description show. */
  it('shows the term-listing phase while running', () => {
    render(<ProgressView progress={{ phase: 'terms', desc: 'Term 2/14: 80 course(s) so far' }} stats={null} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Listing courses…')).toBeInTheDocument()
    expect(screen.getByText('Term 2/14: 80 course(s) so far')).toBeInTheDocument()
  })

  /** While scanning courses, the completed/total count and percentage show. */
  it('shows course progress counts', () => {
    render(<ProgressView progress={{ phase: 'courses', completed: 5, total: 10, pct: 50, desc: '' }} stats={null} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Scanning courses…')).toBeInTheDocument()
    expect(screen.getByText('5 / 10')).toBeInTheDocument()
    expect(screen.getByText('50%')).toBeInTheDocument()
  })

  /** Once complete, the three summary counts show. */
  it('shows the summary stats once complete', () => {
    render(<ProgressView progress={{ phase: 'courses', completed: 1234, total: 1234, pct: 100 }} stats={STATS} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Scan complete')).toBeInTheDocument()
    expect(screen.getByText('14')).toBeInTheDocument()
    expect(screen.getByText((1234).toLocaleString())).toBeInTheDocument()
    expect(screen.getByText('assignments found')).toBeInTheDocument()
    expect(screen.queryByText('Some of Canvas could not be scanned')).not.toBeInTheDocument()
  })

  /** A scan with no matches shows the "none found" notice. */
  it('warns when no Clarity assignments were found', () => {
    render(<ProgressView progress={{ phase: 'courses' }} stats={{ ...STATS, assignments_found: 0 }} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('No Turnitin Clarity assignments found')).toBeInTheDocument()
  })

  /** Skipped terms and courses are listed so staff know the report is incomplete. */
  it('lists terms and courses that could not be scanned', () => {
    const stats = { ...STATS, terms_failed: [118], courses_failed: ['THE-101-OL-A', '42'] }
    render(<ProgressView progress={{ phase: 'courses' }} stats={stats} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Some of Canvas could not be scanned')).toBeInTheDocument()
    expect(screen.getByText('Terms skipped: 118')).toBeInTheDocument()
    expect(screen.getByText('2 course(s) skipped: THE-101-OL-A, 42')).toBeInTheDocument()
  })

  /** An error replaces everything with the message and a working start-over button. */
  it('shows the error and a working start-over button', () => {
    const onReset = vi.fn()
    render(<ProgressView progress={{ phase: 'terms' }} stats={null} error="Scan cancelled." onReset={onReset} />)
    expect(screen.getByText('Scan failed')).toBeInTheDocument()
    expect(screen.getByText('Scan cancelled.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /start over/i }))
    expect(onReset).toHaveBeenCalled()
  })
})
