import { render, screen, fireEvent } from '@testing-library/react'
import RespondusForm from './RespondusForm.jsx'
import { stubFetchWithTerms, pickTerm } from '../../test/terms.js'

/** Renders the form with spy callbacks and returns them. */
function renderForm(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(<RespondusForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />)
  return { onSubmit, onAbort }
}

beforeEach(() => {
  stubFetchWithTerms()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('RespondusForm', () => {
  it('renders the term picker and concurrency with a default of 20', async () => {
    renderForm()
    expect(await screen.findByRole('option', { name: 'Spring 2027' })).toBeInTheDocument()
    expect(screen.getByLabelText('Terms')).toBeInTheDocument()
    expect(screen.getByLabelText('Concurrency')).toHaveValue(20)
    expect(screen.queryByRole('button', { name: 'Abort' })).not.toBeInTheDocument()
  })

  it('requires at least one term', async () => {
    const { onSubmit } = renderForm()
    await screen.findByRole('option', { name: 'Spring 2027' })
    fireEvent.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Pick at least one term.')
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('rejects typed fallback term IDs that are not whole numbers', async () => {
    stubFetchWithTerms({ terms: null })
    const { onSubmit } = renderForm()
    await screen.findByText(/Couldn't load the term list/)
    fireEvent.change(screen.getByLabelText('Terms'), { target: { value: '117, 1.5' } })
    fireEvent.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Term IDs must be whole numbers.')
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('rejects concurrency outside 1-50', async () => {
    const { onSubmit } = renderForm()
    fireEvent.change(screen.getByLabelText('Concurrency'), { target: { value: '51' } })
    await pickTerm('Spring 2026', 'Terms')
    // Submit the form directly: a click would be stopped by the input's native max=50 check first.
    fireEvent.submit(screen.getByRole('button', { name: 'Run audit' }).closest('form'))
    expect(screen.getByRole('alert')).toHaveTextContent('Concurrency must be a whole number between 1 and 50.')
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('submits the picked terms as numeric IDs', async () => {
    const { onSubmit } = renderForm()
    fireEvent.change(screen.getByLabelText('Concurrency'), { target: { value: '5' } })
    await pickTerm('Spring 2026', 'Terms')
    await pickTerm('Fall 2026', 'Terms')
    fireEvent.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(onSubmit).toHaveBeenCalledWith({ term_ids: [117, 120], concurrency: 5 }, expect.any(Function))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('shows a server-side message passed back through the setter', async () => {
    const { onSubmit } = renderForm()
    onSubmit.mockImplementation((_payload, setFormError) => setFormError('Server says no'))
    await pickTerm('Spring 2026', 'Terms')
    fireEvent.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Server says no')
  })

  it('disables inputs and shows Abort while running', () => {
    const { onAbort } = renderForm({ disabled: true, running: true })
    expect(screen.getByLabelText('Terms')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Running…' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })
})
