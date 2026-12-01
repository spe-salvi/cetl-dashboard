import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ProgressView from './ProgressView.jsx'

const IDLE_PROGRESS = { completed: 0, total: 0, pct: 0, desc: '' }

describe('ProgressView', () => {
  it('shows the running phase and progress description', () => {
    render(<ProgressView progress={{ ...IDLE_PROGRESS, pct: 50, desc: 'Fetched 3 course(s)' }} stats={null} error={null} onReset={() => {}} />)
    expect(screen.getByText('Fetching courses…')).toBeInTheDocument()
    expect(screen.getByText('Fetched 3 course(s)')).toBeInTheDocument()
  })

  it('shows the summary pills once stats arrive', () => {
    render(<ProgressView progress={IDLE_PROGRESS} stats={{ total_courses: 1234, semester_type: 'summer', env: 'beta' }} error={null} onReset={() => {}} />)
    expect(screen.getByText('Feed built')).toBeInTheDocument()
    expect(screen.getByText((1234).toLocaleString())).toBeInTheDocument()
    expect(screen.getByText('summer')).toBeInTheDocument()
    expect(screen.getByText('beta')).toBeInTheDocument()
    expect(screen.queryByText('No matching courses were found')).not.toBeInTheDocument()
  })

  it('shows how many empty courses were skipped', () => {
    render(<ProgressView progress={IDLE_PROGRESS} stats={{ total_courses: 5, skipped_empty: 3, semester_type: 'fa-sp', env: 'live' }} error={null} onReset={() => {}} />)
    expect(screen.getByText('skipped (no active teacher or student)')).toBeInTheDocument()
    expect(screen.getByText('3')).toBeInTheDocument()
  })

  it('hides the skipped pill when nothing was skipped', () => {
    render(<ProgressView progress={IDLE_PROGRESS} stats={{ total_courses: 5, skipped_empty: 0, semester_type: 'fa-sp', env: 'live' }} error={null} onReset={() => {}} />)
    expect(screen.queryByText('skipped (no active teacher or student)')).not.toBeInTheDocument()
  })

  it('warns when the run matched no courses', () => {
    render(<ProgressView progress={IDLE_PROGRESS} stats={{ total_courses: 0, semester_type: 'fa-sp', env: 'live' }} error={null} onReset={() => {}} />)
    expect(screen.getByText('No matching courses were found')).toBeInTheDocument()
  })

  it('shows the error and a start-over button', async () => {
    const onReset = vi.fn()
    render(<ProgressView progress={IDLE_PROGRESS} stats={null} error="Run cancelled." onReset={onReset} />)
    expect(screen.getByText('Run failed')).toBeInTheDocument()
    expect(screen.getByText('Run cancelled.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Start over/ }))
    expect(onReset).toHaveBeenCalled()
  })
})
