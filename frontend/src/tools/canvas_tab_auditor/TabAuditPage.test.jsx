import { render, screen, act, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import TabAuditPage from './TabAuditPage.jsx'
import { stubFetchWithTerms, pickTerm } from '../../test/terms.js'

/** Stand-in for the browser's EventSource so tests can push server events by hand. */
class FakeEventSource {
  static instances = []
  /** Registers this instance so tests can find it. */
  constructor(url) {
    this.url = url
    FakeEventSource.instances.push(this)
  }
  /** No-op close, matching the real API. */
  close() {}
  /** Delivers one fake server event to the page's hook. */
  emit(type, data = {}) { this.onmessage({ data: JSON.stringify({ type, data }) }) }
}

/** Builds a minimal fetch Response-like object with a JSON body. */
function jsonResponse(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
  stubFetchWithTerms()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('TabAuditPage', () => {
  it('shows the empty results placeholder before any audit', () => {
    render(<TabAuditPage />)
    expect(screen.getByRole('heading', { name: 'Canvas Tab Auditor' })).toBeInTheDocument()
    expect(screen.getByText('Results will appear here when the audit completes.')).toBeInTheDocument()
  })

  it('runs an audit end to end and shows the summary and results table', async () => {
    const rows = [
      { course_id: 1, sis_id: 'S1', course_code: 'A1', course_name: 'Alpha', status: 'Yes', error: null },
    ]
    stubFetchWithTerms({ other: vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(rows)) })
    const user = userEvent.setup()
    render(<TabAuditPage />)

    await user.type(screen.getByLabelText('Tool / tab name'), 'Zoom')
    await pickTerm('Spring 2026', 'Terms')
    await user.click(screen.getByRole('button', { name: 'Run audit' }))

    expect(await screen.findByText('Audit running…')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Running…' })).toBeDisabled()

    act(() => FakeEventSource.instances[0].emit('result', {
      result: { stats: {
        tool_name: 'Zoom', total_courses: 1, courses_enabled: 1,
        courses_disabled: 0, errors: 0, success_rate: 100,
      } },
    }))

    await waitFor(() => expect(screen.getByRole('heading', { name: 'Summary' })).toBeInTheDocument())
    expect(screen.getByText('Audit complete')).toBeInTheDocument()
    expect(screen.getByText('Alpha')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /download excel/i }))
      .toHaveAttribute('href', '/api/canvas_tab_auditor/job-1/download')
  })
})
