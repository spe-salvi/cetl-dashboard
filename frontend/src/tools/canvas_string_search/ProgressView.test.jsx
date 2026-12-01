import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ProgressView from './ProgressView.jsx'

const RUNNING = { completed: 1, total: 4, pct: 25, desc: 'Searched 1/4 course(s)' }

describe('ProgressView', () => {
  it('shows progress counts while searching', () => {
    render(<ProgressView progress={RUNNING} stats={null} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Searching…')).toBeInTheDocument()
    expect(screen.getByText('Searched 1/4 course(s)')).toBeInTheDocument()
    expect(screen.getByText('1 / 4')).toBeInTheDocument()
    expect(screen.getByText('25%')).toBeInTheDocument()
  })

  it('shows the summary counts when complete', () => {
    const stats = { courses_found: 3, items_found: 12, courses_not_found: [], courses_failed: [] }
    render(<ProgressView progress={{ ...RUNNING, pct: 100 }} stats={stats} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Search complete')).toBeInTheDocument()
    expect(screen.getByText('courses found').previousSibling).toHaveTextContent('3')
    expect(screen.getByText('items matched').previousSibling).toHaveTextContent('12')
    expect(screen.queryByText(/not found/)).not.toBeInTheDocument()
  })

  it('lists courses that could not be found', () => {
    const stats = { courses_found: 1, items_found: 0, courses_not_found: ['BOGUS-1', 'BOGUS-2'] }
    render(<ProgressView progress={RUNNING} stats={stats} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('2 courses not found')).toBeInTheDocument()
    expect(screen.getByText('BOGUS-1, BOGUS-2')).toBeInTheDocument()
  })

  it('lists courses that could not be searched because Canvas errored', () => {
    const stats = { courses_found: 1, items_found: 0, courses_not_found: [], courses_failed: ['LOCKED'] }
    render(<ProgressView progress={RUNNING} stats={stats} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('1 course could not be searched')).toBeInTheDocument()
    expect(screen.getByText('LOCKED')).toBeInTheDocument()
  })

  it('shows the error with a start-over button', async () => {
    const user = userEvent.setup()
    const onReset = vi.fn()
    render(<ProgressView progress={RUNNING} stats={null} error="Search cancelled." onReset={onReset} />)
    expect(screen.getByText('Search failed')).toBeInTheDocument()
    expect(screen.getByText('Search cancelled.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /start over/i }))
    expect(onReset).toHaveBeenCalledTimes(1)
  })
})
