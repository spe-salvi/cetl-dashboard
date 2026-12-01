import { render, screen, fireEvent } from '@testing-library/react'
import ProgressView from './ProgressView.jsx'

const RUNNING = { completed: 2, total: 4, pct: 50, desc: 'THE-101: downloading' }

/** Renders ProgressView with running-state defaults, overridable per test. */
function renderView(props = {}) {
  const onReset = vi.fn()
  render(<ProgressView progress={RUNNING} summary={null} warnings={[]} error={null} downloadUrl={null} onReset={onReset} {...props} />)
  return { onReset }
}

describe('ProgressView', () => {
  it('shows the running phase, status text and counts', () => {
    renderView()
    expect(screen.getByText('Exporting course content…')).toBeInTheDocument()
    expect(screen.getByText('THE-101: downloading')).toBeInTheDocument()
    expect(screen.getByText('2 / 4')).toBeInTheDocument()
    expect(screen.getByText('50%')).toBeInTheDocument()
  })

  it('lists warnings', () => {
    renderView({ warnings: ['1 course(s) failed to export'] })
    expect(screen.getByText('1 course(s) failed to export')).toBeInTheDocument()
  })

  it('shows the summary and download link when complete with an archive', () => {
    renderView({
      summary: { total_courses: 4, succeeded: 3, failed: 1 },
      downloadUrl: '/api/download_course_content/j1/download',
    })
    expect(screen.getByText('Export complete')).toBeInTheDocument()
    expect(screen.getByText('succeeded').previousSibling).toHaveTextContent('3')
    expect(screen.getByRole('link', { name: /Download encrypted archive/ }))
      .toHaveAttribute('href', '/api/download_course_content/j1/download')
  })

  it('explains a missing archive when nothing succeeded', () => {
    renderView({ summary: { total_courses: 2, succeeded: 0, failed: 2 } })
    expect(screen.getByText(/no archive was produced/)).toBeInTheDocument()
    expect(screen.queryByRole('link')).toBeNull()
  })

  it('says so when the term had no courses', () => {
    renderView({ summary: { total_courses: 0, succeeded: 0, failed: 0 } })
    expect(screen.getByText('No courses found for this term.')).toBeInTheDocument()
  })

  it('shows the error box with a working Start over button', () => {
    const { onReset } = renderView({ error: 'Run cancelled.' })
    expect(screen.getByText('Run failed')).toBeInTheDocument()
    expect(screen.getByText('Run cancelled.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Start over/ }))
    expect(onReset).toHaveBeenCalled()
  })
})
