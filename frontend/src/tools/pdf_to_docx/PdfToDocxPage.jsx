/**
 * PDF to DOCX Converter page. The user picks (or drops) one PDF, the page
 * uploads it to POST /api/pdf_to_docx/convert, and the returned DOCX is
 * saved through a temporary download link. No job/SSE machinery is involved.
 */
import { useState, useRef } from 'react'
import styles from './PdfToDocxPage.module.css'

const API_URL = '/api/pdf_to_docx/convert'

/**
 * Reads the download name from a Content-Disposition header. Non-ASCII names
 * arrive in the RFC 5987 form (filename*=utf-8''r%C3%A9sum%C3%A9.docx), so that
 * form is decoded first; otherwise the plain filename="..." is used, then the fallback.
 */
export function filenameFromDisposition(disposition, fallback) {
  const star = (disposition || '').match(/filename\*=(?:utf-8|UTF-8)''([^;]+)/)
  if (star) {
    try {
      return decodeURIComponent(star[1].trim())
    } catch {
      // Malformed percent-encoding: fall through to the other forms.
    }
  }
  const plain = (disposition || '').match(/filename="?([^";]+)"?/)
  return plain ? plain[1] : fallback
}

/**
 * Turns an error response body into one readable message. FastAPI sends a
 * string detail for our own errors but an array of {msg} objects for 422
 * validation errors, which would otherwise show as "[object Object]".
 */
export function errorMessage(body, status) {
  const detail = body && body.detail
  if (Array.isArray(detail)) {
    const msgs = detail.map((d) => (d && d.msg) || String(d)).filter(Boolean)
    if (msgs.length) return msgs.join('; ')
  } else if (typeof detail === 'string' && detail) {
    return detail
  }
  return `Conversion failed (${status}).`
}

/** The converter page: file picker / drop zone, Convert button, and status/error messages. */
export default function PdfToDocxPage() {
  const [file, setFile] = useState(null)
  const [dragOver, setDragOver] = useState(false)
  const [status, setStatus] = useState('idle') // idle | converting | done | error
  const [error, setError] = useState('')
  const inputRef = useRef(null)

  /** Accepts a chosen file if it has a .pdf name, otherwise shows an error and keeps the previous choice. */
  function pickFile(f) {
    if (!f) return
    if (!f.name.toLowerCase().endsWith('.pdf')) {
      setError('Only PDF files are accepted.')
      return
    }
    setError('')
    setStatus('idle')
    setFile(f)
  }

  /** Handles a drag-and-drop onto the drop zone; only a single file is allowed. */
  function handleDrop(e) {
    e.preventDefault()
    setDragOver(false)
    const files = e.dataTransfer.files
    if (files.length > 1) {
      setError('Please upload only one PDF at a time.')
      return
    }
    pickFile(files[0])
  }

  /** Uploads the chosen PDF, then saves the returned DOCX or shows the server's error message. */
  async function handleConvert() {
    if (!file) {
      setError('Select a PDF first.')
      return
    }
    setStatus('converting')
    setError('')

    const formData = new FormData()
    formData.append('file', file)

    try {
      const response = await fetch(API_URL, { method: 'POST', body: formData })
      if (!response.ok) {
        const body = await response.json().catch(() => ({}))
        throw new Error(errorMessage(body, response.status))
      }

      const blob = await response.blob()
      const filename = filenameFromDisposition(
        response.headers.get('Content-Disposition'),
        file.name.replace(/\.pdf$/i, '.docx'),
      )

      const url = window.URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      a.click()
      window.URL.revokeObjectURL(url)

      setStatus('done')
    } catch (err) {
      setError(err.message || 'An error occurred during conversion.')
      setStatus('error')
    }
  }

  return (
    <div className={styles.page}>
      <div className={styles.pageHeader}>
        <h1 className={styles.pageTitle}>PDF to DOCX Converter</h1>
        <p className={styles.pageDesc}>
          Converts a single uploaded PDF into a DOCX file and downloads it
          directly — no Canvas involved, nothing is stored afterward.
        </p>
      </div>

      <div className={styles.card}>
        <label
          className={`${styles.dropZone} ${dragOver ? styles.dropZoneOver : ''}`}
          onDragOver={(e) => { e.preventDefault(); setDragOver(true) }}
          onDragLeave={() => setDragOver(false)}
          onDrop={handleDrop}
        >
          <span>{file ? file.name : 'Drag & drop or click to select a PDF'}</span>
          <input
            ref={inputRef}
            type="file"
            accept=".pdf"
            className={styles.hiddenInput}
            onChange={(e) => {
              pickFile(e.target.files[0])
              // Clear the input so choosing the same file again still fires onChange.
              e.target.value = ''
            }}
          />
        </label>

        {error && <p className={styles.error} role="alert">{error}</p>}

        <div className={styles.actions}>
          <button
            className={styles.submit}
            onClick={handleConvert}
            disabled={!file || status === 'converting'}
          >
            {status === 'converting' ? 'Converting…' : 'Convert'}
          </button>
          {status === 'done' && <span className={styles.doneMsg}>Downloaded.</span>}
        </div>
      </div>
    </div>
  )
}
