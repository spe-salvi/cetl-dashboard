import { render, screen, fireEvent } from '@testing-library/react'
import ReportPanel from './ReportPanel.jsx'

const INFO = {
  filename: 'approved.xlsx', uploaded_at: '2026-10-01T12:00:00+00:00', size_bytes: 10,
  total_rows: 5, approved_rows: 4, canvas_relevant_rows: 2, unparseable_course_rows: 1,
}

/** Renders the panel with spy callbacks and returns them. */
function setup(props = {}) {
  const onUpload = vi.fn()
  const onDelete = vi.fn()
  const utils = render(
    <ReportPanel report={null} loaded busy={false} error="" onUpload={onUpload} onDelete={onDelete} {...props} />,
  )
  return { onUpload, onDelete, ...utils }
}

describe('ReportPanel', () => {
  it('says no report is uploaded once loading finished with none stored', () => {
    setup()
    expect(screen.getByText('No report uploaded yet')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Upload report (.xlsx)' })).toBeEnabled()
    expect(screen.queryByRole('button', { name: 'Remove' })).not.toBeInTheDocument()
  })

  it('shows the stored report name and its row counts', () => {
    setup({ report: INFO })
    expect(screen.getByText('approved.xlsx')).toBeInTheDocument()
    expect(screen.getByText(/4 approved · 2 relevant to Canvas/)).toBeInTheDocument()
    expect(screen.getByText(/1 with an unreadable course/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Replace report' })).toBeInTheDocument()
  })

  it('passes a picked file to onUpload', () => {
    const { onUpload, container } = setup()
    const file = new File(['x'], 'approved.xlsx')
    fireEvent.change(container.querySelector('input[type="file"]'), { target: { files: [file] } })
    expect(onUpload).toHaveBeenCalledWith(file)
  })

  it('calls onDelete from the Remove button', () => {
    const { onDelete } = setup({ report: INFO })
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(onDelete).toHaveBeenCalled()
  })

  it('disables both buttons while busy or while an audit runs', () => {
    setup({ report: INFO, busy: true })
    expect(screen.getByRole('button', { name: 'Working…' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Remove' })).toBeDisabled()
  })

  it('shows an error message', () => {
    setup({ error: 'Expected an .xlsx file.' })
    expect(screen.getByText('Expected an .xlsx file.')).toBeInTheDocument()
  })
})
