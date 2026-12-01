import { renderHook, act, waitFor } from '@testing-library/react'
import { useGradebookExport, JOB_STATE } from './useGradebookExport.js'

/** A minimal EventSource stand-in that records instances so tests can push SSE events. */
class FakeEventSource {
  static instances = []
  constructor(url) {
    this.url = url
    this.closed = false
    FakeEventSource.instances.push(this)
  }
  /** Marks the stream closed, as the hook does when a run ends. */
  close() { this.closed = true }
  /** Delivers one SSE event of the given type and data to the hook. */
  push(type, data = {}) { this.onmessage({ data: JSON.stringify({ type, data }) }) }
}

/** Builds a fetch mock answering each URL+method from a route table of {status, body}. */
function mockFetch(routes) {
  const fetchMock = vi.fn(async (url, opts = {}) => {
    const key = `${opts.method || 'GET'} ${url}`
    const { status = 200, body = {} } = routes[key] || {}
    return { ok: status < 400, status, json: async () => body }
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

/** Starts a run through the hook and returns the hook result plus the SSE stream it opened. */
async function startRun(formData = { archive_password: 'pw' }, setFormError) {
  const hook = renderHook(() => useGradebookExport())
  await act(() => hook.result.current.startRun(formData, setFormError))
  return { hook, es: FakeEventSource.instances.at(-1) }
}

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('useGradebookExport', () => {
  it('posts the form to /api/gradebook_export and opens the job stream', async () => {
    const fetchMock = mockFetch({ 'POST /api/gradebook_export': { status: 202, body: { job_id: 'j1' } } })
    const { hook, es } = await startRun({ archive_password: 'pw', term_id: 117, stop_on_error: false })

    const [url, opts] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/gradebook_export')
    expect(opts.method).toBe('POST')
    expect(JSON.parse(opts.body)).toEqual({ archive_password: 'pw', term_id: 117, stop_on_error: false })
    expect(es.url).toBe('/api/gradebook_export/j1/stream')
    expect(hook.result.current.state).toBe(JOB_STATE.RUNNING)
    expect(hook.result.current.jobId).toBe('j1')
  })

  it('collects progress messages and warnings from the stream', async () => {
    mockFetch({ 'POST /api/gradebook_export': { body: { job_id: 'j1' } } })
    const { hook, es } = await startRun()
    act(() => {
      es.push('start', { message: 'Fetching courses...' })
      es.push('progress', { message: 'A1: exported (1/1)' })
      es.push('warning', { message: '1 course(s) failed' })
    })
    expect(hook.result.current.messages).toEqual(['Fetching courses...', 'A1: exported (1/1)'])
    expect(hook.result.current.warnings).toEqual(['1 course(s) failed'])
  })

  it('on result, loads the per-course rows and exposes the download URL', async () => {
    const rows = [{ course_id: 1, course_code: 'A1', course_name: 'A', succeeded: true, error: null }]
    const fetchMock = mockFetch({
      'POST /api/gradebook_export': { body: { job_id: 'j1' } },
      'GET /api/gradebook_export/j1/courses': { body: rows },
    })
    const { hook, es } = await startRun()
    act(() => es.push('result', { result: { total_courses: 1, succeeded: 1, failed: 0, archive_path: '/tmp/x.zip' } }))

    await waitFor(() => expect(hook.result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(fetchMock).toHaveBeenCalledWith('/api/gradebook_export/j1/courses')
    expect(hook.result.current.courses).toEqual(rows)
    expect(hook.result.current.downloadUrl).toBe('/api/gradebook_export/j1/download')
    expect(es.closed).toBe(true)
  })

  it('completes without fetching courses or offering a download when the term was empty', async () => {
    const fetchMock = mockFetch({ 'POST /api/gradebook_export': { body: { job_id: 'j1' } } })
    const { hook, es } = await startRun()
    act(() => es.push('result', { result: { total_courses: 0, archive_path: null } }))

    expect(hook.result.current.state).toBe(JOB_STATE.COMPLETE)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(hook.result.current.downloadUrl).toBeNull()
  })

  it('shows the job error from the stream', async () => {
    mockFetch({ 'POST /api/gradebook_export': { body: { job_id: 'j1' } } })
    const { hook, es } = await startRun()
    act(() => es.push('error', { error: 'Automatic Canvas login failed: nope' }))
    expect(hook.result.current.state).toBe(JOB_STATE.ERROR)
    expect(hook.result.current.error).toBe('Automatic Canvas login failed: nope')
  })

  it('treats a cancelled event as an error state', async () => {
    mockFetch({ 'POST /api/gradebook_export': { body: { job_id: 'j1' } } })
    const { hook, es } = await startRun()
    act(() => es.push('cancelled'))
    expect(hook.result.current.state).toBe(JOB_STATE.ERROR)
    expect(hook.result.current.error).toBe('Run cancelled.')
  })

  it('reports a lost connection', async () => {
    mockFetch({ 'POST /api/gradebook_export': { body: { job_id: 'j1' } } })
    const { hook, es } = await startRun()
    act(() => es.onerror())
    expect(hook.result.current.error).toBe('Connection to server lost.')
    expect(es.closed).toBe(true)
  })

  it('sends a 422 back to the form and returns to idle', async () => {
    mockFetch({ 'POST /api/gradebook_export': { status: 422, body: { detail: 'bad term' } } })
    const setFormError = vi.fn()
    const { hook } = await startRun({ archive_password: 'pw' }, setFormError)
    expect(setFormError).toHaveBeenCalledWith('bad term')
    expect(hook.result.current.state).toBe(JOB_STATE.IDLE)
    expect(FakeEventSource.instances).toHaveLength(0)
  })

  it('shows other start failures as a run error', async () => {
    mockFetch({ 'POST /api/gradebook_export': { status: 500, body: {} } })
    const { hook } = await startRun()
    expect(hook.result.current.state).toBe(JOB_STATE.ERROR)
    expect(hook.result.current.error).toBe('Failed to start run')
  })

  it('aborts by sending DELETE for the current job', async () => {
    const fetchMock = mockFetch({ 'POST /api/gradebook_export': { body: { job_id: 'j1' } } })
    const { hook } = await startRun()
    await act(() => hook.result.current.abortRun())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/gradebook_export/j1', { method: 'DELETE' })
  })

  it('reset clears the run and closes the stream', async () => {
    mockFetch({ 'POST /api/gradebook_export': { body: { job_id: 'j1' } } })
    const { hook, es } = await startRun()
    act(() => es.push('progress', { message: 'x' }))
    act(() => hook.result.current.reset())
    expect(es.closed).toBe(true)
    expect(hook.result.current.state).toBe(JOB_STATE.IDLE)
    expect(hook.result.current.messages).toEqual([])
    expect(hook.result.current.jobId).toBeNull()
  })
})
