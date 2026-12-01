import { render, screen, fireEvent } from '@testing-library/react'
import DownloadCourseContentForm from './DownloadCourseContentForm.jsx'
import { stubFetchWithTerms, pickTerm } from '../../test/terms.js'

/** Renders the form with spy callbacks and returns them. */
function renderForm(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(<DownloadCourseContentForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />)
  return { onSubmit, onAbort }
}

beforeEach(() => {
  stubFetchWithTerms()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('DownloadCourseContentForm', () => {
  it('renders the term picker with a Default term choice and the export button', async () => {
    renderForm()
    expect(screen.getByLabelText('Term')).toBeInTheDocument()
    expect(await screen.findByRole('option', { name: 'Default term' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Export Courses/ })).toBeEnabled()
  })

  it('submits an empty payload when the default term is kept', async () => {
    const { onSubmit } = renderForm()
    await screen.findByRole('option', { name: 'Spring 2026' })
    fireEvent.click(screen.getByRole('button', { name: /Export Courses/ }))
    expect(onSubmit).toHaveBeenCalledWith({}, expect.any(Function))
  })

  it('submits the picked term as a numeric ID', async () => {
    const { onSubmit } = renderForm()
    await pickTerm('Spring 2026')
    fireEvent.click(screen.getByRole('button', { name: /Export Courses/ }))
    expect(onSubmit).toHaveBeenCalledWith({ term_id: 117 }, expect.any(Function))
  })

  it('rejects a non-positive typed fallback term ID without submitting', async () => {
    stubFetchWithTerms({ terms: null })
    const { onSubmit } = renderForm()
    await screen.findByText(/Couldn't load the term list/)
    fireEvent.change(screen.getByLabelText('Term'), { target: { value: '-3' } })
    fireEvent.click(screen.getByRole('button', { name: /Export Courses/ }))
    expect(onSubmit).not.toHaveBeenCalled()
    expect(screen.getByText('Term ID must be a positive whole number.')).toBeInTheDocument()
  })

  it('shows an error the page passes back through the setter', () => {
    const onSubmit = vi.fn((payload, setError) => setError('Input should be a valid integer'))
    render(<DownloadCourseContentForm onSubmit={onSubmit} onAbort={vi.fn()} disabled={false} running={false} />)
    fireEvent.click(screen.getByRole('button', { name: /Export Courses/ }))
    expect(screen.getByText('Input should be a valid integer')).toBeInTheDocument()
  })

  it('disables inputs and shows Abort while running', () => {
    const { onAbort } = renderForm({ disabled: true, running: true })
    expect(screen.getByLabelText('Term')).toBeDisabled()
    expect(screen.getByRole('button', { name: /Running/ })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })

  it('hides Abort when not running', () => {
    renderForm()
    expect(screen.queryByRole('button', { name: 'Abort' })).toBeNull()
  })
})
