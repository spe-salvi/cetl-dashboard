import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import MsLtiForm from './MsLtiForm.jsx'
import { stubFetchWithTerms, pickTerm } from '../../test/terms.js'

/** Renders the form with spy callbacks and returns them. */
function renderForm(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(<MsLtiForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />)
  return { onSubmit, onAbort }
}

beforeEach(() => {
  stubFetchWithTerms()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('MsLtiForm', () => {
  /** Account and term render; there is no Canvas instance or concurrency choice. */
  it('renders the inputs, with no instance or concurrency choice', () => {
    renderForm()
    expect(screen.getByLabelText('Account ID')).toBeInTheDocument()
    expect(screen.getByLabelText('Term')).toBeInTheDocument()
    expect(screen.queryByLabelText('Canvas instance')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Concurrency')).not.toBeInTheDocument()
  })

  /** Submitting with no term shows an error and doesn't call onSubmit. */
  it('requires a term', async () => {
    const { onSubmit } = renderForm()
    await screen.findByRole('option', { name: 'Spring 2026' })
    await userEvent.click(screen.getByRole('button', { name: 'Scan for MS LTI usage' }))
    expect(screen.getByText('Select a term.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  /** A non-numeric account ID is caught before submitting. */
  it('rejects a non-numeric account ID', async () => {
    const { onSubmit } = renderForm()
    await userEvent.type(screen.getByLabelText('Account ID'), 'abc')
    await pickTerm('Spring 2026')
    await userEvent.click(screen.getByRole('button', { name: 'Scan for MS LTI usage' }))
    expect(screen.getByText('Account ID must be a number.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  /** A minimal submission sends only term_id. */
  it('submits term_id with optional fields omitted', async () => {
    const { onSubmit } = renderForm()
    await pickTerm('Spring 2026')
    await userEvent.click(screen.getByRole('button', { name: 'Scan for MS LTI usage' }))
    expect(onSubmit).toHaveBeenCalledWith({ term_id: 117 }, expect.any(Function))
  })

  /** A filled-in account ID is trimmed, converted to a number and included. */
  it('includes the account ID as a number when filled in', async () => {
    const { onSubmit } = renderForm()
    await userEvent.type(screen.getByLabelText('Account ID'), ' 5 ')
    await pickTerm('Spring 2026')
    await userEvent.click(screen.getByRole('button', { name: 'Scan for MS LTI usage' }))
    expect(onSubmit).toHaveBeenCalledWith({ term_id: 117, account_id: 5 }, expect.any(Function))
  })

  /** While running, the button shows progress text and an Abort button calls onAbort. */
  it('shows Scanning and an Abort button while running', async () => {
    const { onAbort } = renderForm({ disabled: true, running: true })
    expect(screen.getByRole('button', { name: 'Scanning…' })).toBeDisabled()
    expect(screen.getByLabelText('Term')).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })
})
