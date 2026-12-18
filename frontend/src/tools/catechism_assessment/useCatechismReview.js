/**
 * useCatechismReview — manages a catechism_assessment job.
 *
 * Backend contract (see tools/catechism_assessment/routes.py):
 *   POST   /api/catechism_assessment              → { job_id }  (body: { term_id, dates })
 *   GET    /api/catechism_assessment/{id}/stream  → SSE events
 *   GET    /api/catechism_assessment/{id}/rows    → { term, dates, blueprints, sections }
 *   GET    /api/catechism_assessment/{id}/download → Excel report (Blueprints / Sections)
 *   DELETE /api/catechism_assessment/{id}         → request cancellation
 */

import { useState, useRef, useCallback } from 'react'

const API_BASE = '/api/catechism_assessment'

export const JOB_STATE = {
  IDLE:     'idle',
  RUNNING:  'running',
  COMPLETE: 'complete',
  ERROR:    'error',
}

const EMPTY_PROGRESS = { completed: 0, total: 0, pct: 0, desc: '' }
const EMPTY_ROWS = { term: null, dates: null, blueprints: [], sections: [] }

/**
 * Turns a FastAPI error `detail` into display text. Pydantic 422s send a
 * list of `{ msg }` objects, which would crash React if rendered directly.
 */
export function formatDetail(detail) {
  if (!detail) return ''
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    return detail.map(d => (typeof d === 'string' ? d : d?.msg)).filter(Boolean).join(' ')
  }
  return String(detail)
}

/**
 * Hook behind the Catechism Assessment page: starts a review, follows its
 * SSE progress, then loads the blueprint and section rows.
 */
export function useCatechismReview() {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [progress, setProgress] = useState(EMPTY_PROGRESS)
  const [stats, setStats] = useState(null)
  const [rows, setRows] = useState(EMPTY_ROWS)
  const [warnings, setWarnings] = useState([])
  const [error, setError] = useState(null)
  const esRef = useRef(null)

  /** Closes any open stream and returns everything to idle. */
  const reset = useCallback(() => {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
    setState(JOB_STATE.IDLE)
    setJobId(null)
    setProgress(EMPTY_PROGRESS)
    setStats(null)
    setRows(EMPTY_ROWS)
    setWarnings([])
    setError(null)
  }, [])

  /** Stops listening and shows `message` as the failure. */
  const fail = useCallback((message) => {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
    setError(message)
    setState(JOB_STATE.ERROR)
  }, [])

  /**
   * POSTs `{ term_id }`, then listens to the job's events. A 422 goes back
   * to the form via setFormError; other failures go to ERROR.
   */
  const startReview = useCallback(async (formData, setFormError) => {
    reset()
    setState(JOB_STATE.RUNNING)
    try {
      const res = await fetch(API_BASE, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(formData),
      })
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        const msg = formatDetail(body.detail) || 'Failed to start the review'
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

      /** Handles one SSE event from the job registry. */
      es.onmessage = (e) => {
        const event = JSON.parse(e.data)
        const data = event.data || {}
        if (event.type === 'start') {
          setProgress({ ...EMPTY_PROGRESS, desc: data.message || 'Starting…' })
        } else if (event.type === 'progress') {
          setProgress({
            completed: data.completed ?? 0, total: data.total ?? 0,
            pct: data.pct ?? 0, desc: data.desc || '',
          })
        } else if (event.type === 'warning') {
          if (data.message) setWarnings(w => [...w, data.message])
        } else if (event.type === 'result') {
          es.close()
          esRef.current = null
          // JobRegistry emits emit("result", result=...), so the payload is data.result.
          const value = data.result || {}
          setStats(value.stats || null)
          setProgress(p => ({ ...p, pct: 100, desc: 'Complete' }))
          fetch(`${API_BASE}/${job_id}/rows`)
            .then(r => {
              if (!r.ok) throw new Error('Could not load the results')
              return r.json()
            })
            .then(payload => {
              setRows({
                term: payload?.term || null,
                dates: payload?.dates || null,
                blueprints: Array.isArray(payload?.blueprints) ? payload.blueprints : [],
                sections: Array.isArray(payload?.sections) ? payload.sections : [],
              })
              setState(JOB_STATE.COMPLETE)
            })
            .catch(err => fail(err.message))
        } else if (event.type === 'error') {
          fail(data.error || 'An unexpected error occurred.')
        } else if (event.type === 'cancelled') {
          fail('Review cancelled.')
        }
      }

      /** Treats a dropped stream as a failed review. */
      es.onerror = () => {
        if (esRef.current) fail('Connection to server lost.')
      }
    } catch (err) {
      fail(err.message)
    }
  }, [reset, fail])

  /** Asks the server to cancel the running job; the stream then reports "cancelled". */
  const abortReview = useCallback(async () => {
    if (!jobId) return
    try {
      await fetch(`${API_BASE}/${jobId}`, { method: 'DELETE' })
    } catch {
      // ignore: the stream reports the cancellation
    }
  }, [jobId])

  const downloadUrl = jobId ? `${API_BASE}/${jobId}/download` : null

  return {
    state, jobId, progress, stats, rows, warnings, error,
    startReview, abortReview, reset, downloadUrl,
  }
}
