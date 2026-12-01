import { renderHook, act, waitFor } from '@testing-library/react'
import { useUsersReport, JOB_STATE, formatDetail } from './useUsersReport.js'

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

const ROWS = [{ id: 7, name: 'Jo Smith', login_id: 'jsmith', email: 'jo@test.edu' }]
const STATS = { total_scanned: 50, without_sis_id: 1, permission_warning: false, verify_logins: true, unverified: 0 }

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
    expect(formatDetail([{ msg: 'Input should be a valid integer' }, { msg: 'Too big' }]))
      .toBe('Input should be a valid integer Too big')
    expect(formatDetail(undefined)).toBe('')
  })
})

describe('useUsersReport', () => {
  /** The full happy path: POST, stream progress, read stats from data.result, then load rows. */
  it('posts the payload, streams progress, and loads rows on result', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(ROWS))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useUsersReport())

    const payload = { verify_logins: true, concurrency: 20 }
    await act(() => result.current.startReport(payload))

    expect(fetchMock).toHaveBeenCalledWith('/api/users_without_sis_id', expect.objectContaining({
      method: 'POST', body: JSON.stringify(payload),
    }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    const es = FakeEventSource.instances[0]
    expect(es.url).toBe('/api/users_without_sis_id/job-1/stream')

    act(() => es.emit('start', { message: 'Scanning users under account 1...' }))
    expect(result.current.progress.desc).toBe('Scanning users under account 1...')

    act(() => es.emit('progress', { completed: 2, total: 4, pct: 50, desc: 'Verified 2/4 candidate(s)' }))
    expect(result.current.progress).toEqual({ completed: 2, total: 4, pct: 50, desc: 'Verified 2/4 candidate(s)' })

    act(() => es.emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(fetchMock).toHaveBeenLastCalledWith('/api/users_without_sis_id/job-1/rows')
    expect(result.current.rows).toEqual(ROWS)
    expect(result.current.stats).toEqual(STATS)
    expect(result.current.progress.pct).toBe(100)
    expect(result.current.downloadUrl).toBe('/api/users_without_sis_id/job-1/download')
    expect(es.closed).toBe(true)
  })

  /** A failing rows request puts the hook in ERROR instead of storing the error body as rows. */
  it('enters the error state when the rows request fails', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-r' }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Job is not complete' }, { ok: false, status: 409 })))
    const { result } = renderHook(() => useUsersReport())
    await act(() => result.current.startReport({}))

    act(() => FakeEventSource.instances[0].emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.ERROR))
    expect(result.current.error).toMatch(/409/)
    expect(result.current.rows).toEqual([])
  })

  /** A pydantic 422 list goes to the form as plain text and the page stays idle. */
  it('routes a 422 validation list to the form error as text and stays idle', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ loc: ['body', 'concurrency'], msg: 'Input should be less than or equal to 50' }] },
      { ok: false, status: 422 },
    )))
    const setFormError = vi.fn()
    const { result } = renderHook(() => useUsersReport())
    await act(() => result.current.startReport({ concurrency: 99 }, setFormError))
    expect(setFormError).toHaveBeenCalledWith('Input should be less than or equal to 50')
    expect(result.current.state).toBe(JOB_STATE.IDLE)
  })

  /** Any other start failure (e.g. a 503 config error) shows as a page error. */
  it('enters the error state on a non-422 failure', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: 'CANVAS_TOKEN is not set' }, { ok: false, status: 503 },
    )))
    const { result } = renderHook(() => useUsersReport())
    await act(() => result.current.startReport({}, vi.fn()))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('CANVAS_TOKEN is not set')
  })

  /** A start failure whose body isn't JSON falls back to a generic message. */
  it('uses a generic message when the error body is not JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false, status: 502, json: async () => { throw new SyntaxError('bad json') },
    }))
    const { result } = renderHook(() => useUsersReport())
    await act(() => result.current.startReport({}))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Failed to start report')
  })

  /** A network failure on the POST shows as a page error. */
  it('enters the error state when the POST itself throws', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('Failed to fetch')))
    const { result } = renderHook(() => useUsersReport())
    await act(() => result.current.startReport({}))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Failed to fetch')
  })

  /** A job error event shows its message and closes the stream. */
  it('surfaces a job error event', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-2' })))
    const { result } = renderHook(() => useUsersReport())
    await act(() => result.current.startReport({}))
    const es = FakeEventSource.instances[0]
    act(() => es.emit('error', { error: 'Canvas API error 401' }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Canvas API error 401')
    expect(es.closed).toBe(true)
  })

  /** Cancellation and a dropped connection both end in the error state with distinct messages. */
  it('reports a cancelled run and a lost connection as errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-3' })))
    const { result } = renderHook(() => useUsersReport())
    await act(() => result.current.startReport({}))
    act(() => FakeEventSource.instances[0].emit('cancelled'))
    expect(result.current.error).toBe('Report cancelled.')

    await act(() => result.current.startReport({}))
    act(() => FakeEventSource.instances[1].onerror())
    expect(result.current.error).toBe('Connection to server lost.')
  })

  /** Warning events don't change state; the run keeps going. */
  it('ignores warning events while running', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-w' })))
    const { result } = renderHook(() => useUsersReport())
    await act(() => result.current.startReport({}))
    act(() => FakeEventSource.instances[0].emit('warning', { message: 'token lacks permission' }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    expect(result.current.error).toBeNull()
  })

  /** Abort sends DELETE for the current job id. */
  it('abort sends DELETE for the current job', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-4' }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useUsersReport())
    await act(() => result.current.startReport({}))
    await act(() => result.current.abortReport())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/users_without_sis_id/job-4', { method: 'DELETE' })
  })

  /** Abort with no job started does nothing. */
  it('abort without a job makes no request', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useUsersReport())
    await act(() => result.current.abortReport())
    expect(fetchMock).not.toHaveBeenCalled()
  })

  /** Reset returns to idle, closes the stream, and clears the download link. */
  it('reset returns to idle and clears the download link', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-5' })))
    const { result } = renderHook(() => useUsersReport())
    await act(() => result.current.startReport({}))
    act(() => result.current.reset())
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(result.current.downloadUrl).toBeNull()
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })
})
