import { renderHook, act, waitFor } from '@testing-library/react'
import { useTeacherActivityReport, JOB_STATE, formatDetail } from './useTeacherActivityReport.js'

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

const ROWS = [{ 'SIS Course ID': 'THE-101-OL-A', 'Teacher Name': 'Smith, J', 'Student Name': 'Doe, Jane' }]
const STATS = { row_count: 1, course_count: 1, teacher_count: 1, warning_count: 0 }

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
    expect(formatDetail([{ msg: 'Field required' }, { msg: 'Input should be a valid integer' }]))
      .toBe('Field required Input should be a valid integer')
    expect(formatDetail(undefined)).toBe('')
  })
})

describe('useTeacherActivityReport', () => {
  /** The full happy path: POST, stream messages, read stats from data.result, then load rows. */
  it('posts the payload, streams messages, and loads rows on result', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(ROWS))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useTeacherActivityReport())

    const payload = { term_id: 117 }
    await act(() => result.current.startReport(payload))

    expect(fetchMock).toHaveBeenCalledWith('/api/teacher_activity_report', expect.objectContaining({
      method: 'POST', body: JSON.stringify(payload),
    }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    const es = FakeEventSource.instances[0]
    expect(es.url).toBe('/api/teacher_activity_report/job-1/stream')

    act(() => es.emit('start', { message: 'Logging in to Canvas (automatic, with MFA)...' }))
    act(() => es.emit('progress', { message: 'Scraping activity tables for 3 course-teacher pair(s)...' }))
    expect(result.current.messages).toEqual([
      'Logging in to Canvas (automatic, with MFA)...',
      'Scraping activity tables for 3 course-teacher pair(s)...',
    ])

    act(() => es.emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(fetchMock).toHaveBeenLastCalledWith('/api/teacher_activity_report/job-1/rows')
    expect(result.current.rows).toEqual(ROWS)
    expect(result.current.stats).toEqual(STATS)
    expect(result.current.downloadUrl).toBe('/api/teacher_activity_report/job-1/download')
    expect(es.closed).toBe(true)
  })

  /** Warning events are logged and also kept in their own list for the summary. */
  it('collects warning events separately from progress messages', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-w' })))
    const { result } = renderHook(() => useTeacherActivityReport())
    await act(() => result.current.startReport({ term_id: 1 }))
    const es = FakeEventSource.instances[0]
    act(() => es.emit('progress', { message: 'Fetching teacher rosters...' }))
    act(() => es.emit('warning', { message: 'Skipped course 5: could not load its teachers.' }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    expect(result.current.warnings).toEqual(['Skipped course 5: could not load its teachers.'])
    expect(result.current.messages).toHaveLength(2)
  })

  /** A failing rows request puts the hook in ERROR instead of storing the error body as rows. */
  it('enters the error state when the rows request fails', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-r' }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Job is not complete' }, { ok: false, status: 409 })))
    const { result } = renderHook(() => useTeacherActivityReport())
    await act(() => result.current.startReport({ term_id: 1 }))

    act(() => FakeEventSource.instances[0].emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.ERROR))
    expect(result.current.error).toMatch(/409/)
    expect(result.current.rows).toEqual([])
  })

  /** A pydantic 422 list goes to the form as plain text and the page stays idle. */
  it('routes a 422 validation list to the form error as text and stays idle', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ loc: ['body', 'term_id'], msg: 'Input should be a valid integer' }] },
      { ok: false, status: 422 },
    )))
    const setFormError = vi.fn()
    const { result } = renderHook(() => useTeacherActivityReport())
    await act(() => result.current.startReport({ term_id: 'x' }, setFormError))
    expect(setFormError).toHaveBeenCalledWith('Input should be a valid integer')
    expect(result.current.state).toBe(JOB_STATE.IDLE)
  })

  /** Any other start failure (e.g. a 503 config error) shows as a page error. */
  it('enters the error state on a non-422 failure', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: 'CANVAS_TOKEN is not set' }, { ok: false, status: 503 },
    )))
    const { result } = renderHook(() => useTeacherActivityReport())
    await act(() => result.current.startReport({ term_id: 1 }, vi.fn()))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('CANVAS_TOKEN is not set')
  })

  /** A network failure on the POST shows as a page error. */
  it('enters the error state when the POST itself throws', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('Failed to fetch')))
    const { result } = renderHook(() => useTeacherActivityReport())
    await act(() => result.current.startReport({ term_id: 1 }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Failed to fetch')
  })

  /** A job error event (e.g. the automatic login failed) shows its message and closes the stream. */
  it('surfaces a job error event', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-2' })))
    const { result } = renderHook(() => useTeacherActivityReport())
    await act(() => result.current.startReport({ term_id: 1 }))
    const es = FakeEventSource.instances[0]
    act(() => es.emit('error', { error: 'Automatic Canvas login failed: timeout' }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Automatic Canvas login failed: timeout')
    expect(es.closed).toBe(true)
  })

  /** Cancellation and a dropped connection both end in the error state with distinct messages. */
  it('reports a cancelled run and a lost connection as errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-3' })))
    const { result } = renderHook(() => useTeacherActivityReport())
    await act(() => result.current.startReport({ term_id: 1 }))
    act(() => FakeEventSource.instances[0].emit('cancelled'))
    expect(result.current.error).toBe('Run cancelled.')

    await act(() => result.current.startReport({ term_id: 1 }))
    act(() => FakeEventSource.instances[1].onerror())
    expect(result.current.error).toBe('Connection to server lost.')
  })

  /** Abort sends DELETE for the current job id. */
  it('abort sends DELETE for the current job', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-4' }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useTeacherActivityReport())
    await act(() => result.current.startReport({ term_id: 1 }))
    await act(() => result.current.abortReport())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/teacher_activity_report/job-4', { method: 'DELETE' })
  })

  /** Abort with no job started does nothing. */
  it('abort without a job makes no request', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useTeacherActivityReport())
    await act(() => result.current.abortReport())
    expect(fetchMock).not.toHaveBeenCalled()
  })

  /** Reset returns to idle, closes the stream, and clears messages, warnings and the download link. */
  it('reset returns to idle and clears run state', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-5' })))
    const { result } = renderHook(() => useTeacherActivityReport())
    await act(() => result.current.startReport({ term_id: 1 }))
    act(() => FakeEventSource.instances[0].emit('warning', { message: 'Skipped course 9' }))
    act(() => result.current.reset())
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(result.current.downloadUrl).toBeNull()
    expect(result.current.messages).toEqual([])
    expect(result.current.warnings).toEqual([])
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })
})
