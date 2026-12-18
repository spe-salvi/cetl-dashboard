import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import UsersForm from './UsersForm.jsx'

/** Renders the form with spy callbacks and returns them. */
function setup(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(<UsersForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />)
  return { onSubmit, onAbort }
}

describe('UsersForm', () => {
  /** The form shows its inputs with verification on by default and no concurrency input. */
  it('renders the inputs with their defaults', () => {
    setup()
    expect(screen.getByLabelText('Account ID')).toHaveValue('')
    expect(screen.getByRole('checkbox', { name: /Verify against Logins API/ })).toBeChecked()
    expect(screen.queryByLabelText('Concurrency')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Run report' })).toBeEnabled()
  })

  /** Submitting with defaults sends only verify_logins: no account_id, concurrency left to the server. */
  it('submits the default payload without an account id', async () => {
    const { onSubmit } = setup()
    await userEvent.click(screen.getByRole('button', { name: 'Run report' }))
    expect(onSubmit).toHaveBeenCalledWith({ verify_logins: true }, expect.any(Function))
  })

  /** A typed account id is sent as a number. */
  it('includes a numeric account id when entered', async () => {
    const { onSubmit } = setup()
    await userEvent.type(screen.getByLabelText('Account ID'), ' 42 ')
    await userEvent.click(screen.getByRole('button', { name: 'Run report' }))
    expect(onSubmit.mock.calls[0][0]).toEqual({ verify_logins: true, account_id: 42 })
  })

  /** A non-numeric account id is rejected locally instead of silently scanning the default account. */
  it('rejects a non-numeric account id', async () => {
    const { onSubmit } = setup()
    await userEvent.type(screen.getByLabelText('Account ID'), 'abc')
    await userEvent.click(screen.getByRole('button', { name: 'Run report' }))
    expect(onSubmit).not.toHaveBeenCalled()
    expect(screen.getByText('Account ID must be a positive whole number.')).toBeInTheDocument()
  })

  /** Unticking verification sends verify_logins false. */
  it('sends verify_logins false when verification is off', async () => {
    const { onSubmit } = setup()
    await userEvent.click(screen.getByRole('checkbox', { name: /Verify against Logins API/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Run report' }))
    expect(onSubmit.mock.calls[0][0].verify_logins).toBe(false)
  })

  /** An error passed back through setError (e.g. a server 422) appears under the form. */
  it('shows an error reported back by the submit handler', async () => {
    const onSubmit = vi.fn((payload, setError) => setError('Input should be a valid integer'))
    render(<UsersForm onSubmit={onSubmit} onAbort={vi.fn()} disabled={false} running={false} />)
    await userEvent.click(screen.getByRole('button', { name: 'Run report' }))
    expect(screen.getByText('Input should be a valid integer')).toBeInTheDocument()
  })

  /** While running, inputs are disabled and an Abort button calls onAbort. */
  it('disables inputs and offers abort while running', async () => {
    const { onAbort } = setup({ disabled: true, running: true })
    expect(screen.getByLabelText('Account ID')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Running…' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalled()
  })
})
