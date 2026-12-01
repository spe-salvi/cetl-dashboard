import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { vi } from 'vitest'
import ParentFileCard from './ParentFileCard.jsx'

const STORED = {
  filename: 'Partnership Parents.csv', size_bytes: 1234,
  uploaded_at: '2026-11-10T18:00:00+00:00', student_count: 640,
}

/** A fetch mock answering each call in turn with { ok, status, body }. */
function mockFetch(...responses) {
  global.fetch = vi.fn()
  for (const r of responses) {
    global.fetch.mockResolvedValueOnce({
      ok: r.ok ?? true, status: r.status ?? 200, json: async () => r.body,
    })
  }
}

describe('ParentFileCard', () => {
  it('says when no file is stored', async () => {
    mockFetch({ body: null })
    render(<ParentFileCard />)
    expect(await screen.findByText(/No file uploaded/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Upload file' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remove' })).not.toBeInTheDocument()
  })

  it('shows the stored file with its student count', async () => {
    mockFetch({ body: STORED })
    render(<ParentFileCard />)
    expect(await screen.findByText('Partnership Parents.csv')).toBeInTheDocument()
    expect(screen.getByText(/640 students/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Replace file' })).toBeInTheDocument()
  })

  it('uploads a picked file and shows the result', async () => {
    mockFetch({ body: null }, { body: STORED })
    render(<ParentFileCard />)
    await screen.findByText(/No file uploaded/)

    const file = new File(['a,b'], 'Partnership Parents.csv', { type: 'text/csv' })
    fireEvent.change(screen.getByLabelText('Parent email file'), { target: { files: [file] } })

    expect(await screen.findByText('Partnership Parents.csv')).toBeInTheDocument()
    const [url, opts] = global.fetch.mock.calls[1]
    expect(url).toBe('/api/gk_student_activity/parents_file')
    expect(opts.method).toBe('POST')
    expect(opts.body.get('file').name).toBe('Partnership Parents.csv')
  })

  it('shows why an upload was refused', async () => {
    mockFetch({ body: null }, { ok: false, status: 422, body: { detail: 'The file needs a student email column' } })
    render(<ParentFileCard />)
    await screen.findByText(/No file uploaded/)
    fireEvent.change(screen.getByLabelText('Parent email file'), {
      target: { files: [new File(['x'], 'x.csv')] },
    })
    expect(await screen.findByText(/needs a student email column/)).toBeInTheDocument()
  })

  it('removes the stored file', async () => {
    mockFetch({ body: STORED }, { body: { deleted: true } })
    render(<ParentFileCard />)
    fireEvent.click(await screen.findByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(screen.getByText(/No file uploaded/)).toBeInTheDocument())
    expect(global.fetch.mock.calls[1][1].method).toBe('DELETE')
  })

  it('disables the buttons while a report runs', async () => {
    mockFetch({ body: STORED })
    render(<ParentFileCard disabled />)
    expect(await screen.findByRole('button', { name: 'Replace file' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Remove' })).toBeDisabled()
  })
})
