/**
 * useReadyGoFeed — manages readygo_feed job lifecycle.
 *
 * Unlike every other tool, this one has no single "rows"/"download" — its
 * natural output unit is the segment, each downloadable as its own CSV.
 *
 * Backend contract (see tools/readygo_feed/routes.py):
 *   GET    /api/readygo_feed/config                          → { default_term, default_search_term }
 *   POST   /api/readygo_feed                                 → { job_id }
 *   GET    /api/readygo_feed/{id}/stream                     → SSE events
 *   GET    /api/readygo_feed/{id}/segments                   → [{ label, count, added, removed }]
 *   GET    /api/readygo_feed/{id}/segments/{label}/download  → CSV for that segment
 *   GET    /api/readygo_feed/{id}/segments/{label}/changes   → CSV of courses added/removed since
 *                                                              the previous run of the same term
 *   DELETE /api/readygo_feed/{id}                             → request cancellation
 */

import { useState, useRef, useCallback } from 'react'

const API_BASE = '/api/readygo_feed'

export const JOB_STATE = {
  IDLE:     'idle',
  RUNNING:  'running',
  COMPLETE: 'complete',
  ERROR:    'error',
}

/**
 * Turns a FastAPI error `detail` into display text. Pydantic 422s send an
 * array of `{ msg, ... }` objects, which React can't render directly, so
 * their messages are joined into one string.
 */
export function formatDetail(detail) {
  if (!detail) return ''
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map(d => d?.msg || String(d)).join(' ')
  return String(detail)
}

/**
 * Reads a response body as JSON, returning an empty object when the body
 * isn't JSON (e.g. a plain-text 500 from a proxy).
 */
async function readJson(res) {
  try {
    return await res.json()
  } catch {
    return {}
  }
}

/**
 * React hook behind the ReadyGo Feed page: starts a run, follows its SSE
 * progress stream, then loads the segment list when the job finishes.
 */
export function useReadyGoFeed() {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [progress, setProgress] = useState({ completed: 0, total: 0, pct: 0, desc: '' })
  const [stats, setStats] = useState(null)
  const [segments, setSegments] = useState([])
  const [error, setError] = useState(null)
  const esRef = useRef(null)

  /** Closes any open stream and returns every piece of state to idle. */
  const reset = useCallback(() => {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
    setState(JOB_STATE.IDLE)
    setJobId(null)
    setProgress({ completed: 0, total: 0, pct: 0, desc: '' })
    setStats(null)
    setSegments([])
    setError(null)
  }, [])

  /**
   * Submits the form payload, then listens to the job's event stream. A 422
   * goes back to the form via `setFormError`; other failures put the hook
   * in the ERROR state.
   */
  const startRun = useCallback(async (formData, setFormError) => {
    reset()
    setState(JOB_STATE.RUNNING)

    try {
      const res = await fetch(API_BASE, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(formData),
      })
      if (!res.ok) {
        const err = await readJson(res)
        const msg = formatDetail(err.detail) || 'Failed to start run'
        if (res.status === 422 && setFormError) {
          setFormError(msg)
          setState(JOB_STATE.IDLE)
          return
        }
        throw new Error(msg)
      }
      const { job_id } = await res.json()
      setJobId(job_id)

      const es = new EventSource(`${API_BASE}/${job_id}/stream`)
      esRef.current = es

      /** Handles one server-sent job event (start/progress/result/error/cancelled). */
      es.onmessage = (e) => {
        const event = JSON.parse(e.data)
        const data = event.data || {}

        if (event.type === 'start') {
          setProgress({ completed: 0, total: 0, pct: 0, desc: data.message || 'Starting...' })
        }
        else if (event.type === 'progress') {
          setProgress({
            completed: data.completed ?? 0,
            total: data.total ?? 0,
            pct: data.pct ?? 0,
            desc: data.desc || '',
          })
        }
        else if (event.type === 'warning') {
          // Surfaced via stats.total_courses === 0 once the run completes.
        }
        else if (event.type === 'result') {
          es.close()
          esRef.current = null
          // JobRegistry emits emit("result", result=...), so the payload is data.result.
          const value = data.result || {}
          setStats(value.stats || null)
          fetch(`${API_BASE}/${job_id}/segments`)
            .then(async r => {
              if (!r.ok) {
                const body = await readJson(r)
                throw new Error(formatDetail(body.detail) || `Failed to load segments (HTTP ${r.status})`)
              }
              return r.json()
            })
            .then(segmentList => {
              setSegments(Array.isArray(segmentList) ? segmentList : [])
              setState(JOB_STATE.COMPLETE)
            })
            .catch(err => {
              setError(err.message)
              setState(JOB_STATE.ERROR)
            })
        }
        else if (event.type === 'error') {
          es.close()
          esRef.current = null
          setError(data.error || 'An unexpected error occurred.')
          setState(JOB_STATE.ERROR)
        }
        else if (event.type === 'cancelled') {
          es.close()
          esRef.current = null
          setError('Run cancelled.')
          setState(JOB_STATE.ERROR)
        }
      }

      /** Treats a dropped stream as a failed run. */
      es.onerror = () => {
        if (esRef.current) { esRef.current.close(); esRef.current = null }
        setError('Connection to server lost.')
        setState(JOB_STATE.ERROR)
      }

    } catch (err) {
      setError(err.message)
      setState(JOB_STATE.ERROR)
    }
  }, [reset])

  /** Asks the server to cancel the current job; the stream then reports it. */
  const abortRun = useCallback(async () => {
    if (!jobId) return
    try {
      await fetch(`${API_BASE}/${jobId}`, { method: 'DELETE' })
    } catch (e) {
      // ignore — SSE will surface the cancellation event
    }
  }, [jobId])

  /** Builds the CSV download link for one segment of the current job. */
  const segmentDownloadUrl = useCallback(
    (label) => jobId ? `${API_BASE}/${jobId}/segments/${encodeURIComponent(label)}/download` : null,
    [jobId],
  )

  /** Builds the changes-file link for one segment of the current job. */
  const segmentChangesUrl = useCallback(
    (label) => jobId ? `${API_BASE}/${jobId}/segments/${encodeURIComponent(label)}/changes` : null,
    [jobId],
  )

  return {
    state, jobId, progress, stats, segments, error,
    startRun, abortRun, reset, segmentDownloadUrl, segmentChangesUrl,
  }
}
