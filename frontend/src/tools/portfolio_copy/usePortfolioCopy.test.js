import { renderHook, act, waitFor } from '@testing-library/react'
import { usePortfolioCopy, useProfilesAndConfig, JOB_STATE, formatDetail } from './usePortfolioCopy.js'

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

const PAYLOAD = { profile: 'faculty_awards', dry_run: true, env: 'live', emails: null, dest_account_id: 362 }
const SUMMARY = {
  dry_run: true, env: 'live', profile: 'faculty_awards', portfolios_scanned: 2,
  portfolios_not_found: 0, copies_succeeded: 2, copies_failed: 0, sub_accounts_failed: [],
}
const ROWS = [{ source_id: 101, source_code: 'P-A', dest_id: null, success: true, error: null }]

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
    expect(formatDetail([{ msg: 'Input should be greater than 0' }, { msg: 'B' }])).toBe('Input should be greater than 0 B')
    expect(formatDetail(undefined)).toBe('')
  })
})

describe('usePortfolioCopy', () => {
  it('posts the payload, streams progress, and loads rows and summary from data.result', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(ROWS))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => usePortfolioCopy())

    await act(() => result.current.startRun(PAYLOAD))
    expect(fetchMock).toHaveBeenCalledWith('/api/portfolio_copy', expect.objectContaining({
      method: 'POST', body: JSON.stringify(PAYLOAD),
    }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    const es = FakeEventSource.instances[0]
    expect(es.url).toBe('/api/portfolio_copy/job-1/stream')

    act(() => es.emit('start', { profile: 'faculty_awards' }))
    expect(result.current.progress.desc).toBe('Starting…')
    act(() => es.emit('progress', { message: 'Processing sub-account: HSS' }))
    expect(result.current.progress.desc).toBe('Processing sub-account: HSS')
    expect(result.current.downloadUrl).toBeNull()

    act(() => es.emit('result', { result: { summary: SUMMARY } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(fetchMock).toHaveBeenLastCalledWith('/api/portfolio_copy/job-1/rows')
    expect(result.current.summary).toEqual(SUMMARY)
    expect(result.current.rows).toEqual(ROWS)
    expect(result.current.downloadUrl).toBe('/api/portfolio_copy/job-1/download')
    expect(es.closed).toBe(true)
  })

  it('goes to the error state when the rows request fails instead of using the error body as rows', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-2' }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Job is not complete' }, { ok: false, status: 409 })))
    const { result } = renderHook(() => usePortfolioCopy())
    await act(() => result.current.startRun(PAYLOAD))
    act(() => FakeEventSource.instances[0].emit('result', { result: { summary: SUMMARY } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.ERROR))
    expect(result.current.error).toBe('Could not load results')
    expect(result.current.rows).toEqual([])
  })

  it('routes a 422 validation list to the form error as text and stays idle', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: [{ loc: ['body', 'dest_account_id'], msg: 'Input should be greater than 0' }] },
      { ok: false, status: 422 },
    )))
    const setFormError = vi.fn()
    const { result } = renderHook(() => usePortfolioCopy())
    await act(() => result.current.startRun({ ...PAYLOAD, dest_account_id: 0 }, setFormError))
    expect(setFormError).toHaveBeenCalledWith('Input should be greater than 0')
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(FakeEventSource.instances).toHaveLength(0)
  })

  it('routes a 422 string detail to the form error', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(
      { detail: 'CANVAS_BASE_URL_BETA is not configured' }, { ok: false, status: 422 },
    )))
    const setFormError = vi.fn()
    const { result } = renderHook(() => usePortfolioCopy())
    await act(() => result.current.startRun(PAYLOAD, setFormError))
    expect(setFormError).toHaveBeenCalledWith('CANVAS_BASE_URL_BETA is not configured')
  })

  it('enters the error state on a non-422 failure, with a fallback when the body is not JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false, status: 500, json: async () => { throw new Error('not json') },
    }))
    const { result } = renderHook(() => usePortfolioCopy())
    await act(() => result.current.startRun(PAYLOAD, vi.fn()))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Failed to start run')
  })

  it('surfaces a job error event', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-3' })))
    const { result } = renderHook(() => usePortfolioCopy())
    await act(() => result.current.startRun(PAYLOAD))
    act(() => FakeEventSource.instances[0].emit('error', { error: 'Canvas API error 401' }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('Canvas API error 401')
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })

  it('reports a cancelled run and a lost connection as errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-4' })))
    const { result } = renderHook(() => usePortfolioCopy())
    await act(() => result.current.startRun(PAYLOAD))
    act(() => FakeEventSource.instances[0].emit('cancelled'))
    expect(result.current.error).toBe('Run cancelled.')

    await act(() => result.current.startRun(PAYLOAD))
    act(() => FakeEventSource.instances[1].onerror())
    expect(result.current.error).toBe('Connection to server lost.')
  })

  it('shows warning messages as progress without leaving the running state', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-5' })))
    const { result } = renderHook(() => usePortfolioCopy())
    await act(() => result.current.startRun(PAYLOAD))
    act(() => FakeEventSource.instances[0].emit('warning', { message: 'Failed to fetch courses for HSS' }))
    expect(result.current.state).toBe(JOB_STATE.RUNNING)
    expect(result.current.progress.desc).toBe('Failed to fetch courses for HSS')
  })

  it('abort sends DELETE for the current job', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-6' }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => usePortfolioCopy())
    await act(() => result.current.startRun(PAYLOAD))
    await act(() => result.current.abortRun())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/portfolio_copy/job-6', { method: 'DELETE' })
  })

  it('reset returns to idle and closes the stream', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-7' })))
    const { result } = renderHook(() => usePortfolioCopy())
    await act(() => result.current.startRun(PAYLOAD))
    act(() => result.current.reset())
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(result.current.jobId).toBeNull()
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })
})

describe('useProfilesAndConfig', () => {
  it('loads profiles and configured environments', async () => {
    const profiles = [{ key: 'faculty_awards', label: 'Faculty Awards' }]
    vi.stubGlobal('fetch', vi.fn(url => Promise.resolve(url.endsWith('/profiles')
      ? jsonResponse(profiles)
      : jsonResponse({ beta_configured: true, test_configured: false }))))
    const { result } = renderHook(() => useProfilesAndConfig())
    await waitFor(() => expect(result.current.profiles).toEqual(profiles))
    expect(result.current.betaConfigured).toBe(true)
    expect(result.current.testConfigured).toBe(false)
  })

  it('keeps an empty profile list when the profiles request fails', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({ detail: 'boom' }, { ok: false, status: 500 })))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useProfilesAndConfig())
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
    await act(async () => {})
    expect(result.current.profiles).toEqual([])
    expect(result.current.betaConfigured).toBe(false)
  })
})
