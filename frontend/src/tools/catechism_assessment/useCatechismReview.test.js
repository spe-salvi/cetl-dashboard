import { renderHook, act, waitFor } from '@testing-library/react'
import { useCatechismReview, JOB_STATE, formatDetail } from './useCatechismReview.js'

/** Stand-in for the browser's EventSource so tests can push server events by hand. */
class FakeEventSource {
  static instances = []
  constructor(url) {
    this.url = url
    this.closed = false
    FakeEventSource.instances.push(this)
  }
  close() { this.closed = true }
  emit(type, data = {}) { this.onmessage({ data: JSON.stringify({ type, data }) }) }
}

/** A fetch Response-like object with a JSON body. */
function jsonResponse(body, { ok = true, status = 200 } = {}) {
  return { ok, status, json: async () => body }
}

const STATS = { blueprints: 1, blueprints_with_issues: 1, sections: 2, sections_with_issues: 1 }
const ROWS = {
  term: { id: 121, name: 'Fall 2026' },
  dates: { main: { exam1: { open: '2026-09-06', close: '2026-09-12' } } },
  blueprints: [{ course_id: 10, course_code: 'BP-THE-101', issues: [] }],
  sections: [{ course_id: 20, course_code: 'THE-101-A', issues: ['x'] }],
}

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
    expect(formatDetail([{ msg: 'Input should be greater than 0' }, 'B'])).toBe('Input should be greater than 0 B')
    expect(formatDetail(null)).toBe('')
  })
})

describe('useCatechismReview', () => {
  it('posts the term, streams progress and warnings, and loads rows from data.result', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-1' }))
      .mockResolvedValueOnce(jsonResponse(ROWS))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useCatechismReview())

    await act(() => result.current.startReview({ term_id: 121 }))
    expect(fetchMock).toHaveBeenCalledWith('/api/catechism_assessment', expect.objectContaining({
      method: 'POST', body: JSON.stringify({ term_id: 121 }),
    }))
    const es = FakeEventSource.instances[0]
    expect(es.url).toBe('/api/catechism_assessment/job-1/stream')

    act(() => es.emit('start', { message: 'Finding…' }))
    expect(result.current.progress.desc).toBe('Finding…')
    act(() => es.emit('progress', { completed: 1, total: 4, pct: 25, desc: 'Checking blueprints' }))
    expect(result.current.progress).toEqual({ completed: 1, total: 4, pct: 25, desc: 'Checking blueprints' })
    act(() => es.emit('warning', { message: 'Could not read THE-101-Z: 500' }))
    expect(result.current.warnings).toEqual(['Could not read THE-101-Z: 500'])

    act(() => es.emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.COMPLETE))
    expect(es.closed).toBe(true)
    expect(fetchMock).toHaveBeenLastCalledWith('/api/catechism_assessment/job-1/rows')
    expect(result.current.stats).toEqual(STATS)
    expect(result.current.rows).toEqual(ROWS)
    expect(result.current.downloadUrl).toBe('/api/catechism_assessment/job-1/download')
  })

  it('sends a 422 back to the form as text', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(
      jsonResponse({ detail: [{ msg: 'Input should be greater than 0' }] }, { ok: false, status: 422 }),
    ))
    const setFormError = vi.fn()
    const { result } = renderHook(() => useCatechismReview())
    await act(() => result.current.startReview({ term_id: 0 }, setFormError))
    expect(setFormError).toHaveBeenCalledWith('Input should be greater than 0')
    expect(result.current.state).toBe(JOB_STATE.IDLE)
  })

  it('goes to ERROR when the start request fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(
      jsonResponse({ detail: 'CANVAS_TOKEN is not set' }, { ok: false, status: 503 }),
    ))
    const { result } = renderHook(() => useCatechismReview())
    await act(() => result.current.startReview({ term_id: 121 }))
    expect(result.current.state).toBe(JOB_STATE.ERROR)
    expect(result.current.error).toBe('CANVAS_TOKEN is not set')
  })

  it('goes to ERROR when the rows request is not OK', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({ job_id: 'job-2' }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Job is not complete' }, { ok: false, status: 409 })))
    const { result } = renderHook(() => useCatechismReview())
    await act(() => result.current.startReview({ term_id: 121 }))
    act(() => FakeEventSource.instances[0].emit('result', { result: { stats: STATS } }))
    await waitFor(() => expect(result.current.state).toBe(JOB_STATE.ERROR))
    expect(result.current.error).toBe('Could not load the results')
    expect(result.current.rows.sections).toEqual([])
  })

  it('reports error and cancelled events, and a lost connection', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-3' })))
    const { result } = renderHook(() => useCatechismReview())

    await act(() => result.current.startReview({ term_id: 121 }))
    act(() => FakeEventSource.instances[0].emit('error', { error: 'Term 121 was not found in Canvas.' }))
    expect(result.current.error).toBe('Term 121 was not found in Canvas.')

    await act(() => result.current.startReview({ term_id: 121 }))
    act(() => FakeEventSource.instances[1].emit('cancelled'))
    expect(result.current.error).toBe('Review cancelled.')

    await act(() => result.current.startReview({ term_id: 121 }))
    act(() => FakeEventSource.instances[2].onerror())
    expect(result.current.error).toBe('Connection to server lost.')
    expect(result.current.state).toBe(JOB_STATE.ERROR)
  })

  it('aborts with DELETE and resets to idle', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ job_id: 'job-4' }))
    vi.stubGlobal('fetch', fetchMock)
    const { result } = renderHook(() => useCatechismReview())
    await act(() => result.current.startReview({ term_id: 121 }))
    await act(() => result.current.abortReview())
    expect(fetchMock).toHaveBeenLastCalledWith('/api/catechism_assessment/job-4', { method: 'DELETE' })
    act(() => result.current.reset())
    expect(result.current.state).toBe(JOB_STATE.IDLE)
    expect(FakeEventSource.instances[0].closed).toBe(true)
  })
})
