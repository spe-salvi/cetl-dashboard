import { renderHook, act, waitFor } from '@testing-library/react'
import { useTiiClarityCourses, JOB_STATE, formatDetail } from './useTiiClarityCourses.js'

/** Stand-in for the browser's EventSource so tests can push server events by hand. */
class FakeEventSource {
  static instances = []
  /** Records the stream URL and registers this instance so tests can find it. */
  constructor(url) {
    this.url = url
    this.closed = false
    FakeEventSource.instances.push(this)
  }
  /** Marks the stream closed, like the real close(). */
  close() { this.closed = true }
  /** Delivers one fake server event to the hook. */
  emit(type, data = {}) { this.onmessage({ data: JSON.stringify({ type, data }) }) }
}

/** Builds a minimal fetch Response-like object with a JSON body. */
function jsonResponse(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

const ROWS = [{ assignment_id: 50, course_id: 'THE-101-OL-A', assignment_name: 'Essay 1', clarity_type: 'Writing Clarity' }]
const STATS = { terms_scanned: 1, courses_found: 3, assignments_found: 1, terms_failed: [], courses_failed: [] }

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('formatDetail', () => {
  /** Strings pass through, pydantic arrays are joined, and missing details become empty text. */
  it('passes strings through and joins pydantic error lists', () => {
    expect(formatDetail('nope')).toBe('nope')
    expect(formatDetail([{ msg: 'Input should be a valid integer' }, { msg: 'Field required' }]))
      .toBe('Input should be a valid integer Field required')
    expect(formatDetail(undefined)).toBe('')
  })
})

describe('useTiiClarityCourses', () => {
  /** The full happy path: POST, progress, stats read from data.result, then rows loaded. */
  it('posts the payload, tracks progress, and loads rows on result', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(ROWS))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useTiiClarityCourses())

    const payload = { env: 'live', terms: [117] }
    await act(() => result.current.startScan(payload))

    expect(fetchMock).toHaveBeenCalledWith('/api/tii_clarity_courses', expect.objectContaining({
      method: 'POST', body: JSON.stringify(payload),
    }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    const es = FakeEventSource.instances[0]
    expect(es.url).toBe('/api/tii_clarity_courses/job-1/stream')

    act(() => es.emit('start', { message: 'Scanning 1 term(s) for courses...' }))
    expect(result.current.progress.desc).toBe('Scanning 1 term(s) for courses...')
    act(() => es.emit('progress', { phase: 'courses', completed: 2, total: 3, pct: 67, desc: 'Scanned 2/3 course(s)' }))
    expect(result.current.progress).toEqual({ phase: 'courses', completed: 2, total: 3, pct: 67, desc: 'Scanned 2/3 course(s)' })

    act(() => es.emit('result', { result: { stats: STATS, row_count: 1 } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(fetchMock).toHaveBeenLastCalledWith('/api/tii_clarity_courses/job-1/rows')
    expect(result.current.rows).toEqual(ROWS)
    expect(result.current.stats).toEqual(STATS)
    expect(result.current.downloadUrl).toBe('/api/tii_clarity_courses/job-1/download')
    expect(es.closed).toBe(true)
  })

  /** Warning events (skipped terms/courses) are collected without ending the run. */
  it('collects warning events', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-w' })))
    const { result } = renderHook(() => useTiiClarityCourses())
    await act(() => result.current.startScan({ env: 'live' }))
    act(() => FakeEventSource.instances[0].emit('warning', { message: 'Could not scan course A-1: 403' }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    expect(result.current.warnings).toEqual(['Could not scan course A-1: 403'])
  })

  /** A failing rows request puts the hook in ERROR instead of storing the error body as rows. */
  it('enters the error state when the rows request fails', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-r' }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Job is not complete (status: running)' }, { ok: false, status: 409 })))
    const { result } = renderHook(() => useTiiClarityCourses())
    await act(() => result.current.startScan({ env: 'live' }))

    act(() => FakeEventSource.instances[0].emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.ERROR))
    expect(result.current.error).toBe('Job is not complete (status: running)')
    expect(result.current.rows).toEqual([])
  })

  /** A pydantic 422 list goes to the form as plain text and the page stays idle. */
  it('routes a 422 validation list to the form error as text and stays idle', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ loc: ['body', 'terms', 0], msg: 'Input should be a valid integer' }] },
      { ok: false, status: 422 },
    )))
    const setFormError = vi.fn()
    const { result } = renderHook(() => useTiiClarityCourses())
    await act(() => result.current.startScan({ terms: ['x'] }, setFormError))
    expect(setFormError).toHaveBeenCalledWith('Input should be a valid integer')
    expect(result.current.state).toBe(JOB_STATE.IDLE)
  })

  /** Any other start failure (e.g. a 503 config error) shows as a page error. */
  it('enters the error state on a non-422 failure', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: 'CANVAS_TOKEN is not set' }, { ok: false, status: 503 },
    )))
    const { result } = renderHook(() => useTiiClarityCourses())
    await act(() => result.current.startScan({ env: 'live' }, vi.fn()))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('CANVAS_TOKEN is not set')
  })

  /** A network failure on the POST shows as a page error. */
  it('enters the error state when the POST itself throws', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('Failed to fetch')))
    const { result } = renderHook(() => useTiiClarityCourses())
    await act(() => result.current.startScan({ env: 'live' }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Failed to fetch')
  })

  /** A job error event shows its message and closes the stream. */
  it('surfaces a job error event', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-2' })))
    const { result } = renderHook(() => useTiiClarityCourses())
    await act(() => result.current.startScan({ env: 'live' }))
    const es = FakeEventSource.instances[0]
    act(() => es.emit('error', { error: 'Unauthorized' }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Unauthorized')
    expect(es.closed).toBe(true)
  })

  /** Cancellation and a dropped connection both end in the error state with distinct messages. */
  it('reports a cancelled scan and a lost connection as errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-3' })))
    const { result } = renderHook(() => useTiiClarityCourses())
    await act(() => result.current.startScan({ env: 'live' }))
    act(() => FakeEventSource.instances[0].emit('cancelled'))
    expect(result.current.error).toBe('Scan cancelled.')

    await act(() => result.current.startScan({ env: 'live' }))
    act(() => FakeEventSource.instances[1].onerror())
    expect(result.current.error).toBe('Connection to server lost.')
  })

  /** Abort sends DELETE for the current job id. */
  it('abort sends DELETE for the current job', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-4' }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useTiiClarityCourses())
    await act(() => result.current.startScan({ env: 'live' }))
    await act(() => result.current.abortScan())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/tii_clarity_courses/job-4', { method: 'DELETE' })
  })

  /** Abort with no job started does nothing. */
  it('abort without a job makes no request', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useTiiClarityCourses())
    await act(() => result.current.abortScan())
    expect(fetchMock).not.toHaveBeenCalled()
  })

  /** Reset returns to idle, closes the stream, and clears warnings and the download link. */
  it('reset returns to idle and clears run state', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-5' })))
    const { result } = renderHook(() => useTiiClarityCourses())
    await act(() => result.current.startScan({ env: 'live' }))
    act(() => FakeEventSource.instances[0].emit('warning', { message: 'Skipped course 9' }))
    act(() => result.current.reset())
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(result.current.downloadUrl).toBeNull()
    expect(result.current.warnings).toEqual([])
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })
})
