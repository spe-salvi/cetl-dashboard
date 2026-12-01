import { render, screen, fireEvent } from '@testing-library/react'
import ProgressView from './ProgressView.jsx'

const RUNNING = { completed: 3, total: 10, pct: 30, desc: 'Auditing courses' }

describe('ProgressView', () => {
  it('shows progress counts while the audit runs', () => {
    render(<ProgressView progress={RUNNING} stats={null} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Auditing…')).toBeInTheDocument()
    expect(screen.getByText('Auditing courses')).toBeInTheDocument()
    expect(screen.getByText('3 / 10')).toBeInTheDocument()
    expect(screen.getByText('30%')).toBeInTheDocument()
  })

  it('shows the stat pills once complete', () => {
    const stats = { total_courses: 10, courses_with_errors: 4, api_errors: 0 }
    render(<ProgressView progress={{ ...RUNNING, pct: 100 }} stats={stats} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Audit complete')).toBeInTheDocument()
    expect(screen.getByText('courses').previousSibling).toHaveTextContent('10')
    expect(screen.getByText('with errors').previousSibling).toHaveTextContent('4')
    expect(screen.queryByText('API errors')).not.toBeInTheDocument()
  })

  it('shows the API-error pill only when some courses failed', () => {
    const stats = { total_courses: 10, courses_with_errors: 4, api_errors: 2 }
    render(<ProgressView progress={RUNNING} stats={stats} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('API errors').previousSibling).toHaveTextContent('2')
  })

  it('shows the error and a Start over button that resets', () => {
    const onReset = vi.fn()
    render(<ProgressView progress={RUNNING} stats={null} error="Audit cancelled." onReset={onReset} />)
    expect(screen.getByText('Audit failed')).toBeInTheDocument()
    expect(screen.getByText('Audit cancelled.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Start over/ }))
    expect(onReset).toHaveBeenCalled()
  })
})
