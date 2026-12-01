import { renderHook, act, waitFor } from '@testing-library/react'
import { useActivityReport, JOB_STATE, formatDetail } from './useActivityReport.js'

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

const ROWS = [{ sortable_name: 'Doe, Jane', sis_course_id: '202530-THE-101-OL-A', level: 'undergrad', failing: true }]
const PAYLOAD = { term_id: 1, level: 'both', concurrency: 20, submission_concurrency: 5 }
const STATS = { term_name: 'Fall 2026', row_count: 1, failing_count: 1, counts_by_level: { undergrad: 1 } }

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('formatDetail', () => {
  it('passes strings through and joins pydantic error lists', () => {
    expect(formatDetail('nope')).toBe('nope')
    expect(formatDetail([{ msg: 'Value error, A' }, { msg: 'B' }])).toBe('Value error, A B')
    expect(formatDetail(undefined)).toBe('')
  })
})

describe('useActivityReport', () => {
  it('posts the payload, streams progress, and loads rows and stats from data.result', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(ROWS))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useActivityReport())

    await act(() => result.current.startReport(PAYLOAD))

    expect(fetchMock).toHaveBeenCalledWith('/api/ol_student_activity', expect.objectContaining({
      method: 'POST', body: JSON.stringify(PAYLOAD),
    }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    const es = FakeEventSource.instances[0]
    expect(es.url).toBe('/api/ol_student_activity/job-1/stream')

    act(() => es.emit('start', { message: 'Resolving enrollment term...' }))
    expect(result.current.progress.desc).toBe('Resolving enrollment term...')
    act(() => es.emit('progress', { message: 'Found 3 undergrad course(s).' }))
    expect(result.current.progress.desc).toBe('Found 3 undergrad course(s).')

    act(() => es.emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(fetchMock).toHaveBeenLastCalledWith('/api/ol_student_activity/job-1/rows')
    expect(result.current.rows).toEqual(ROWS)
    expect(result.current.stats).toEqual(STATS)
    expect(result.current.downloadUrl).toBe('/api/ol_student_activity/job-1/download')
    expect(es.closed).toBe(true)
  })

  it('goes to the error state when the rows request fails instead of using the error body as rows', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-2' }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Job is not complete' }, { ok: false, status: 409 })))
    const { result } = renderHook(() => useActivityReport())
    await act(() => result.current.startReport(PAYLOAD))
    act(() => FakeEventSource.instances[0].emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.ERROR))
    expect(result.current.error).toBe('Could not load results')
    expect(result.current.rows).toEqual([])
  })

  it('routes a 422 validation list to the form error as text and stays idle', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ loc: ['body'], msg: 'Value error, Provide exactly one of term_id or term_name.' }] },
      { ok: false, status: 422 },
    )))
    const setFormError = vi.fn()
    const { result } = renderHook(() => useActivityReport())
    await act(() => result.current.startReport({ level: 'both' }, setFormError))
    expect(setFormError).toHaveBeenCalledWith('Value error, Provide exactly one of term_id or term_name.')
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(FakeEventSource.instances).toHaveLength(0)
  })

  it('enters the error state on a non-422 failure', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: 'CANVAS_TOKEN is not set' }, { ok: false, status: 503 },
    )))
    const { result } = renderHook(() => useActivityReport())
    await act(() => result.current.startReport(PAYLOAD, vi.fn()))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('CANVAS_TOKEN is not set')
  })

  it('falls back to a generic message when the error body is not JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false, status: 500, json: async () => { throw new Error('not json') },
    }))
    const { result } = renderHook(() => useActivityReport())
    await act(() => result.current.startReport(PAYLOAD))
    expect(result.current.error).toBe('Failed to start run')
  })

  it('surfaces a job error event', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-3' })))
    const { result } = renderHook(() => useActivityReport())
    await act(() => result.current.startReport(PAYLOAD))
    act(() => FakeEventSource.instances[0].emit('error', { error: 'No enrollment term found with id 999' }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('No enrollment term found with id 999')
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })

  it('reports a cancelled run and a lost connection as errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-4' })))
    const { result } = renderHook(() => useActivityReport())
    await act(() => result.current.startReport(PAYLOAD))
    act(() => FakeEventSource.instances[0].emit('cancelled'))
    expect(result.current.error).toBe('Run cancelled.')

    await act(() => result.current.startReport(PAYLOAD))
    act(() => FakeEventSource.instances[1].onerror())
    expect(result.current.error).toBe('Connection to server lost.')
  })

  it('ignores warning events without leaving the running state', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-5' })))
    const { result } = renderHook(() => useActivityReport())
    await act(() => result.current.startReport(PAYLOAD))
    act(() => FakeEventSource.instances[0].emit('warning', { message: '2 Canvas request(s) failed' }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    expect(result.current.error).toBeNull()
  })

  it('abort sends DELETE for the current job', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-6' }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useActivityReport())
    await act(() => result.current.startReport(PAYLOAD))
    await act(() => result.current.abortReport())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/ol_student_activity/job-6', { method: 'DELETE' })
  })

  it('reset returns to idle, closes the stream and clears the download link', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-7' })))
    const { result } = renderHook(() => useActivityReport())
    await act(() => result.current.startReport(PAYLOAD))
    act(() => result.current.reset())
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(result.current.downloadUrl).toBeNull()
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })
})
