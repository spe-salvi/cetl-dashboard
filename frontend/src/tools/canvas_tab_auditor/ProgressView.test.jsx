import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ProgressView from './ProgressView.jsx'

const RUNNING = { completed: 30, total: 120, pct: 25, desc: 'Auditing for "Zoom"' }
const STATS = {
  tool_name: 'Zoom', total_courses: 1200, courses_enabled: 900,
  courses_disabled: 300, errors: 0, success_rate: 100,
}

describe('ProgressView', () => {
  it('shows counts, percent, and description while running', () => {
    render(<ProgressView progress={RUNNING} stats={null} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('Auditing…')).toBeInTheDocument()
    expect(screen.getByText('Auditing for "Zoom"')).toBeInTheDocument()
    expect(screen.getByText('30 / 120')).toBeInTheDocument()
    expect(screen.getByText('25%')).toBeInTheDocument()
  })

  it('shows the summary numbers once complete', () => {
    render(
      <ProgressView
        progress={{ completed: 1200, total: 1200, pct: 100, desc: 'Complete' }}
        stats={STATS} error={null} onReset={vi.fn()}
      />,
    )
    expect(screen.getByText('Audit complete')).toBeInTheDocument()
    expect(screen.getByText('with tool').previousSibling).toHaveTextContent('900')
    expect(screen.getByText('without tool').previousSibling).toHaveTextContent('300')
    expect(screen.getByText('success rate').previousSibling).toHaveTextContent('100%')
  })

  it('shows an errors count only when some courses errored', () => {
    const { rerender } = render(
      <ProgressView progress={RUNNING} stats={STATS} error={null} onReset={vi.fn()} />,
    )
    expect(screen.queryByText('errors')).not.toBeInTheDocument()

    rerender(<ProgressView progress={RUNNING} stats={{ ...STATS, errors: 4 }} error={null} onReset={vi.fn()} />)
    expect(screen.getByText('errors').previousSibling).toHaveTextContent('4')
  })

  it('shows the failure message and a Start over button that resets', async () => {
    const user = userEvent.setup()
    const onReset = vi.fn()
    render(<ProgressView progress={RUNNING} stats={null} error="Audit cancelled." onReset={onReset} />)
    expect(screen.getByText('Audit failed')).toBeInTheDocument()
    expect(screen.getByText('Audit cancelled.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /start over/i }))
    expect(onReset).toHaveBeenCalledTimes(1)
  })
})
