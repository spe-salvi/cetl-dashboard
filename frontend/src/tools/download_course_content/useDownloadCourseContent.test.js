import { renderHook, act, waitFor } from '@testing-library/react'
import { useDownloadCourseContent, JOB_STATE } from './useDownloadCourseContent.js'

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
async function startRun(formData = {}, setFormError) {
  const hook = renderHook(() => useDownloadCourseContent())
  await act(() => hook.result.current.startRun(formData, setFormError))
  return { hook, es: FakeEventSource.instances.at(-1) }
}

const POST = 'POST /api/download_course_content'

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('useDownloadCourseContent', () => {
  it('posts the form to /api/download_course_content and opens the job stream', async () => {
    const fetchMock = mockFetch({ [POST]: { status: 202, body: { job_id: 'j1' } } })
    const { hook, es } = await startRun({ term_id: 117 })

    const [url, opts] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/download_course_content')
    expect(opts.method).toBe('POST')
    expect(JSON.parse(opts.body)).toEqual({ term_id: 117 })
    expect(es.url).toBe('/api/download_course_content/j1/stream')
    expect(hook.result.current.state).toBe(JOB_STATE.RUNNING)
  })

  it('tracks per-course progress and warnings from the stream', async () => {
    mockFetch({ [POST]: { body: { job_id: 'j1' } } })
    const { hook, es } = await startRun()
    act(() => {
      es.push('start', { message: 'Fetching courses for term 117...' })
      es.push('progress', { course_id: 5, course_code: 'THE-101', status: 'done', completed: 1, total: 4, pct: 25 })
      es.push('warning', { message: '1 course(s) failed to export' })
    })
    const r = hook.result.current
    expect(r.progress).toEqual({ completed: 1, total: 4, pct: 25, desc: 'THE-101: done' })
    expect(r.courseStatuses[5]).toEqual({ course_code: 'THE-101', status: 'done' })
    expect(r.warnings).toEqual(['1 course(s) failed to export'])
  })

  it('on result, loads course rows and offers the download when an archive exists', async () => {
    const rows = [{ course_id: 1, course_code: 'A1', course_name: 'A', succeeded: true, error: null }]
    const fetchMock = mockFetch({
      [POST]: { body: { job_id: 'j1' } },
      'GET /api/download_course_content/j1/courses': { body: rows },
    })
    const { hook, es } = await startRun()
    act(() => es.push('result', { result: { total_courses: 1, succeeded: 1, failed: 0, has_archive: true } }))

    await waitFor(() => expect(hook.result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(fetchMock).toHaveBeenCalledWith('/api/download_course_content/j1/courses')
    expect(hook.result.current.courses).toEqual(rows)
    expect(hook.result.current.summary.succeeded).toBe(1)
    expect(hook.result.current.downloadUrl).toBe('/api/download_course_content/j1/download')
    expect(es.closed).toBe(true)
  })

  it('offers no download when no course succeeded', async () => {
    mockFetch({
      [POST]: { body: { job_id: 'j1' } },
      'GET /api/download_course_content/j1/courses': { body: [] },
    })
    const { hook, es } = await startRun()
    act(() => es.push('result', { result: { total_courses: 2, succeeded: 0, failed: 2, has_archive: false } }))
    await waitFor(() => expect(hook.result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(hook.result.current.downloadUrl).toBeNull()
  })

  it('completes without fetching courses when the term was empty', async () => {
    const fetchMock = mockFetch({ [POST]: { body: { job_id: 'j1' } } })
    const { hook, es } = await startRun()
    act(() => es.push('result', { result: { total_courses: 0, has_archive: false } }))
    expect(hook.result.current.state).toBe(JOB_STATE.COMPLETE)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('goes to the error state when the courses fetch fails instead of using the error body as rows', async () => {
    mockFetch({
      [POST]: { body: { job_id: 'j1' } },
      'GET /api/download_course_content/j1/courses': { status: 409, body: { detail: 'Job is not complete' } },
    })
    const { hook, es } = await startRun()
    act(() => es.push('result', { result: { total_courses: 1, has_archive: true } }))
    await waitFor(() => expect(hook.result.current.state).toBe(JOB_STATE.ERROR))
    expect(hook.result.current.error).toMatch(/HTTP 409/)
    expect(hook.result.current.courses).toEqual([])
  })

  it('shows the job error from the stream', async () => {
    mockFetch({ [POST]: { body: { job_id: 'j1' } } })
    const { hook, es } = await startRun()
    act(() => es.push('error', { error: 'Missing required environment variable: ZIP_PASSWORD' }))
    expect(hook.result.current.state).toBe(JOB_STATE.ERROR)
    expect(hook.result.current.error).toBe('Missing required environment variable: ZIP_PASSWORD')
  })

  it('treats a cancelled event as an error state', async () => {
    mockFetch({ [POST]: { body: { job_id: 'j1' } } })
    const { hook, es } = await startRun()
    act(() => es.push('cancelled'))
    expect(hook.result.current.state).toBe(JOB_STATE.ERROR)
    expect(hook.result.current.error).toBe('Run cancelled.')
  })

  it('reports a lost connection', async () => {
    mockFetch({ [POST]: { body: { job_id: 'j1' } } })
    const { hook, es } = await startRun()
    act(() => es.onerror())
    expect(hook.result.current.error).toBe('Connection to server lost.')
    expect(es.closed).toBe(true)
  })

  it('sends a string 422 detail back to the form and returns to idle', async () => {
    mockFetch({ [POST]: { status: 422, body: { detail: 'bad term' } } })
    const setFormError = vi.fn()
    const { hook } = await startRun({}, setFormError)
    expect(setFormError).toHaveBeenCalledWith('bad term')
    expect(hook.result.current.state).toBe(JOB_STATE.IDLE)
    expect(FakeEventSource.instances).toHaveLength(0)
  })

  it('joins a Pydantic 422 detail array into one readable message', async () => {
    mockFetch({ [POST]: { status: 422, body: { detail: [
      { loc: ['body', 'term_id'], msg: 'Input should be a valid integer', type: 'int_parsing' },
      { loc: ['body'], msg: 'Second problem', type: 'x' },
    ] } } })
    const setFormError = vi.fn()
    await startRun({ term_id: 'x' }, setFormError)
    expect(setFormError).toHaveBeenCalledWith('Input should be a valid integer; Second problem')
  })

  it('shows other start failures as a run error', async () => {
    mockFetch({ [POST]: { status: 500, body: {} } })
    const { hook } = await startRun()
    expect(hook.result.current.state).toBe(JOB_STATE.ERROR)
    expect(hook.result.current.error).toBe('Failed to start run')
  })

  it('aborts by sending DELETE for the current job', async () => {
    const fetchMock = mockFetch({ [POST]: { body: { job_id: 'j1' } } })
    const { hook } = await startRun()
    await act(() => hook.result.current.abortRun())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/download_course_content/j1', { method: 'DELETE' })
  })

  it('reset clears the run and closes the stream', async () => {
    mockFetch({ [POST]: { body: { job_id: 'j1' } } })
    const { hook, es } = await startRun()
    act(() => es.push('warning', { message: 'x' }))
    act(() => hook.result.current.reset())
    expect(es.closed).toBe(true)
    expect(hook.result.current.state).toBe(JOB_STATE.IDLE)
    expect(hook.result.current.warnings).toEqual([])
    expect(hook.result.current.jobId).toBeNull()
  })
})
