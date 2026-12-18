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

/** Answers the page's GET /instances with `list`, and hands every other request to `other`. */
function withInstances(other, list = []) {
  return (url, init) => (String(url).endsWith('/instances') ? Promise.resolve(jsonResponse(list)) : other(url, init))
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
    stubFetchWithTerms({ other: withInstances(vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-9' }))
      .mockResolvedValueOnce(jsonResponse(rows))) })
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
    stubFetchWithTerms({ other: withInstances(vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ msg: 'Input should be less than or equal to 50' }] }, { ok: false, status: 422 },
    ))) })
    render(<RespondusPage />)
    await pickTerm('Spring 2026', 'Terms')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Run audit' })) })
    expect(screen.getByRole('alert')).toHaveTextContent('Input should be less than or equal to 50')
    expect(FakeEventSource.instances).toHaveLength(0)
  })

  it('prepares an update on the Update tab, keeping the chosen terms', async () => {
    const plan = {
      source: { course_id: 1411, name: 'E-Learning File Sharing', url: '', module: 'm', missing: [] },
      courses: [{ course_id: 50, sis_course_id: 'BIO-A', course_name: 'Biology', url: '', engines: ['Classic'],
                  error: null, notes: [], issues: [], actions: [{ kind: 'enable_tab', label: 'Turn on the LockDown Browser tab' }] }],
      stats: { courses: 1, with_exams: 1, to_change: 1, changes: 1, no_exams: 0, failed: 0 },
    }
    const other = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'plan-1' }))
      .mockResolvedValueOnce(jsonResponse(plan))
    stubFetchWithTerms({ other: withInstances(other) })
    render(<RespondusPage />)

    await pickTerm('Spring 2026', 'Terms')
    fireEvent.click(screen.getByRole('tab', { name: 'Update' }))
    expect(screen.getByText('Prepare the update to see every change before anything is made in Canvas.')).toBeInTheDocument()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Prepare update' })) })
    expect(other).toHaveBeenCalledWith('/api/respondus_settings/plan', expect.objectContaining({ method: 'POST' }))
    expect(JSON.parse(other.mock.calls[0][1].body).term_ids).toHaveLength(1)

    await act(async () => { FakeEventSource.instances[0].emit('result', { result: {} }) })
    expect(await screen.findByText('Turn on the LockDown Browser tab')).toBeInTheDocument()
    expect(screen.getByText('Update prepared')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Apply update' })).toBeEnabled()
    expect(screen.getByRole('tab', { name: 'Audit' })).toBeEnabled()
  })

  it('offers the Canvas instances the server lists, kept across Audit and Update', async () => {
    const other = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-1' }))
    stubFetchWithTerms({ other: withInstances(other, [
      { key: 'live', label: 'Live', host: 'school.instructure.com', configured: true },
      { key: 'beta', label: 'Beta', host: 'school.beta.instructure.com', configured: true },
      { key: 'test', label: 'Test', host: null, configured: false },
    ]) })
    render(<RespondusPage />)
    fireEvent.click(await screen.findByRole('button', { name: 'Beta' }))
    expect(screen.getByRole('button', { name: 'Test' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Run audit on Beta' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('tab', { name: 'Update' }))
    expect(screen.getByRole('button', { name: 'Prepare update on Beta' })).toBeInTheDocument()

    await pickTerm('Spring 2026', 'Terms')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Prepare update on Beta' })) })
    expect(JSON.parse(other.mock.calls[0][1].body).instance).toBe('beta')
  })
})
