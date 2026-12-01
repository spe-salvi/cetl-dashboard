import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import ProgressView from './ProgressView.jsx'

/** Renders ProgressView with empty defaults, overridden by props. */
function renderView(props = {}) {
  const onReset = vi.fn()
  render(
    <ProgressView messages={[]} summary={null} warnings={[]} error={null} downloadUrl={null}
      onReset={onReset} {...props} />,
  )
  return { onReset }
}

describe('ProgressView', () => {
  it('shows the latest step on its own and earlier steps in the log', () => {
    renderView({ messages: ['Logging in to Canvas...', 'A1: exported (1/2)'] })
    expect(screen.getByText('Exporting gradebooks…')).toBeInTheDocument()
    expect(screen.getByText('A1: exported (1/2)')).toBeInTheDocument()
    expect(screen.getByText('Logging in to Canvas...')).toBeInTheDocument()
  })

  it('lists warnings', () => {
    renderView({ warnings: ['1 course(s) failed to export — see the results for detail.'] })
    expect(screen.getByText(/1 course\(s\) failed to export/)).toBeInTheDocument()
  })

  it('summarises a finished run with a download link', () => {
    renderView({
      summary: { total_courses: 3, succeeded: 2, failed: 1 },
      downloadUrl: '/api/gradebook_export/j1/download',
    })
    expect(screen.getByText('Export complete')).toBeInTheDocument()
    expect(screen.getByText('3')).toBeInTheDocument()
    expect(screen.getByText('2')).toBeInTheDocument()
    expect(screen.getByText('1')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Download encrypted archive/ }))
      .toHaveAttribute('href', '/api/gradebook_export/j1/download')
  })

  it('explains an empty term', () => {
    renderView({ summary: { total_courses: 0, succeeded: 0, failed: 0 } })
    expect(screen.getByText('No courses found for this term.')).toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })

  it('explains when no course succeeded so there is no archive', () => {
    renderView({ summary: { total_courses: 2, succeeded: 0, failed: 2 } })
    expect(screen.getByText('No courses succeeded — no archive was produced.')).toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })

  it('shows the error with a Start over button', async () => {
    const user = userEvent.setup()
    const { onReset } = renderView({ error: 'Automatic Canvas login failed: bad TOTP' })
    expect(screen.getByText('Run failed')).toBeInTheDocument()
    expect(screen.getByText('Automatic Canvas login failed: bad TOTP')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /Start over/ }))
    expect(onReset).toHaveBeenCalledTimes(1)
  })
})
