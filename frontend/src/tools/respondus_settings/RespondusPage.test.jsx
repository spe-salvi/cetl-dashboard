import { render, screen, fireEvent, act } from '@testing-library/react'
import RespondusPage from './RespondusPage.jsx'
import { stubFetchWithTerms, pickTerm } from '../../test/terms.js'

/** Stand-in for the browser's EventSource so the test can push server events by hand. */
class FakeEventSource {
  static instances = []
  /** Registers this instance so the test can find it. */
  constructor(url) {
    this.url = url
    FakeEventSource.instances.push(this)
  }
  /** No-op close, like the real one. */
  close() {}
  /** Delivers one fake server event to the hook. */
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

describe('RespondusPage', () => {
  it('starts with the form and an empty results panel', () => {
    render(<RespondusPage />)
    expect(screen.getByRole('heading', { name: 'Respondus Settings Audit' })).toBeInTheDocument()
    expect(screen.getByText('Results will appear here when the audit completes.')).toBeInTheDocument()
  })

  it('runs an audit end to end and shows the summary table and stats', async () => {
    const rows = [{
      sis_course_id: 'THE-101', course_name: 'Theology', any_present: true, tab_enabled: true,
      has_page: false, has_file: false, has_link: false, has_classic_quiz: false, has_new_quiz: false,
    }]
    stubFetchWithTerms({ other: vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-9' }))
      .mockResolvedValueOnce(jsonResponse(rows)) })
    render(<RespondusPage />)

    await pickTerm('Spring 2026', 'Terms')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Run audit' })) })
    expect(screen.getByText('Audit running…')).toBeInTheDocument()

    await act(async () => {
      FakeEventSource.instances[0].emit('result', {
        result: { stats: { total_courses: 1, courses_with_errors: 0, api_errors: 0 } },
      })
    })

    expect(await screen.findByText('Theology')).toBeInTheDocument()
    expect(screen.getByText('Audit complete')).toBeInTheDocument()
    expect(screen.getByText('with errors')).toBeInTheDocument()
  })

  it('shows a 422 from the server under the form without starting a run', async () => {
    stubFetchWithTerms({ other: vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ msg: 'Input should be less than or equal to 50' }] }, { ok: false, status: 422 },
    )) })
    render(<RespondusPage />)
    await pickTerm('Spring 2026', 'Terms')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Run audit' })) })
    expect(screen.getByRole('alert')).toHaveTextContent('Input should be less than or equal to 50')
    expect(FakeEventSource.instances).toHaveLength(0)
  })
})
