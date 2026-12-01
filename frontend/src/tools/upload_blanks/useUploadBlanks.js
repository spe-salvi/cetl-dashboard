/**
 * useUploadBlanks — manages the upload job's lifecycle: start it, follow its
 * progress stream, and load the per-student results when it finishes.
 * (The pickers and the preview are plain requests handled by SetupForm.)
 */

import { useState, useRef, useCallback } from 'react'
import { API_BASE, formatDetail } from './api.js'

export const JOB_STATE = {
  IDLE:     'idle',
  RUNNING:  'running',
  COMPLETE: 'complete',
  ERROR:    'error',
}

const NO_PROGRESS = { completed: 0, total: 0, pct: 0, desc: '' }

/** React hook that runs one upload job. The page reads its state to decide what to show. */
export function useUploadBlanks() {
  const [state, setState] = useState(JOB_STATE.IDLE)
  const [jobId, setJobId] = useState(null)
  const [progress, setProgress] = useState(NO_PROGRESS)
  const [stats, setStats] = useState(null)
  const [warnings, setWarnings] = useState([])
  const [rows, setRows] = useState([])
  const [error, setError] = useState(null)
  const esRef = useRef(null)

  /** Closes any open progress stream and clears everything back to the starting state. */
  const reset = useCallback(() => {
    if (esRef.current) { esRef.current.close(); esRef.current = null }
    setState(JOB_STATE.IDLE)
    setJobId(null)
    setProgress(NO_PROGRESS)
    setStats(null)
    setWarnings([])
    setRows([])
    setError(null)
  }, [])

  /** Starts the upload on the server, then follows its progress stream until it ends. */
  const startUpload = useCallback(async (payload, setFormError) => {
    reset()
    setState(JOB_STATE.RUNNING)

    try {
      const res = await fetch(API_BASE, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        const msg = formatDetail(err.detail) || 'Failed to start the upload'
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

      /** Handles one progress event from the server. */
      es.onmessage = (e) => {
        const event = JSON.parse(e.data)
        const data = event.data || {}

        if (event.type === 'start') {
          setProgress({ ...NO_PROGRESS, desc: data.message || 'Starting…' })
        } else if (event.type === 'progress') {
          setProgress(p => ({
            completed: data.completed ?? p.completed,
            total: data.total ?? p.total,
            pct: data.pct ?? p.pct,
            desc: data.desc || data.message || p.desc,
          }))
        } else if (event.type === 'warning') {
          if (data.message) setWarnings(w => [...w, data.message])
        } else if (event.type === 'result') {
          es.close()
          esRef.current = null
          // JobRegistry emits the payload as data.result.
          const value = data.result || {}
          setStats(value.stats || null)
          setProgress(p => ({ ...p, pct: 100, desc: 'Complete' }))
          fetch(`${API_BASE}/${job_id}/rows`)
            .then(r => {
              if (!r.ok) throw new Error('Could not load results')
              return r.json()
            })
            .then(rowsPayload => {
              setRows(rowsPayload)
              setState(JOB_STATE.COMPLETE)
            })
            .catch(err => {
              setError(err.message)
              setState(JOB_STATE.ERROR)
            })
        } else if (event.type === 'error') {
          es.close()
          esRef.current = null
          setError(data.error || 'An unexpected error occurred.')
          setState(JOB_STATE.ERROR)
        } else if (event.type === 'cancelled') {
          es.close()
          esRef.current = null
          setError('Upload cancelled. Blanks already submitted stay submitted.')
          setState(JOB_STATE.ERROR)
        }
      }

      /** The stream dropped (server down or network issue). */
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

  /** Asks the server to cancel the running upload; the stream then reports it. */
  const abortUpload = useCallback(async () => {
    if (!jobId) return
    try {
      await fetch(`${API_BASE}/${jobId}`, { method: 'DELETE' })
    } catch {
      // ignore: the stream will surface the cancellation
    }
  }, [jobId])

  const downloadUrl = jobId ? `${API_BASE}/${jobId}/download` : null

  return {
    state, jobId, progress, stats, warnings, rows, error,
    startUpload, abortUpload, reset, downloadUrl,
  }
}
