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
  /** The form shows its inputs with verification on and concurrency 20 by default. */
  it('renders the inputs with their defaults', () => {
    setup()
    expect(screen.getByLabelText('Account ID')).toHaveValue('')
    expect(screen.getByRole('checkbox', { name: /Verify against Logins API/ })).toBeChecked()
    expect(screen.getByLabelText('Concurrency')).toHaveValue(20)
    expect(screen.getByRole('button', { name: 'Run report' })).toBeEnabled()
  })

  /** Submitting with defaults sends verify_logins and concurrency but no account_id. */
  it('submits the default payload without an account id', async () => {
    const { onSubmit } = setup()
    await userEvent.click(screen.getByRole('button', { name: 'Run report' }))
    expect(onSubmit).toHaveBeenCalledWith({ verify_logins: true, concurrency: 20 }, expect.any(Function))
  })

  /** A typed account id is sent as a number. */
  it('includes a numeric account id when entered', async () => {
    const { onSubmit } = setup()
    await userEvent.type(screen.getByLabelText('Account ID'), ' 42 ')
    await userEvent.click(screen.getByRole('button', { name: 'Run report' }))
    expect(onSubmit.mock.calls[0][0]).toEqual({ verify_logins: true, concurrency: 20, account_id: 42 })
  })

  /** A non-numeric account id is rejected locally instead of silently scanning the default account. */
  it('rejects a non-numeric account id', async () => {
    const { onSubmit } = setup()
    await userEvent.type(screen.getByLabelText('Account ID'), 'abc')
    await userEvent.click(screen.getByRole('button', { name: 'Run report' }))
    expect(onSubmit).not.toHaveBeenCalled()
    expect(screen.getByText('Account ID must be a positive whole number.')).toBeInTheDocument()
  })

  /** A blank concurrency (which native min/max checks let through) is rejected by the form's own check. */
  it('rejects a blank concurrency', async () => {
    const { onSubmit } = setup()
    await userEvent.clear(screen.getByLabelText('Concurrency'))
    await userEvent.click(screen.getByRole('button', { name: 'Run report' }))
    expect(onSubmit).not.toHaveBeenCalled()
    expect(screen.getByText('Concurrency must be between 1 and 50.')).toBeInTheDocument()
  })

  /** Unticking verification hides concurrency and sends verify_logins false. */
  it('hides concurrency when verification is off', async () => {
    const { onSubmit } = setup()
    await userEvent.click(screen.getByRole('checkbox', { name: /Verify against Logins API/ }))
    expect(screen.queryByLabelText('Concurrency')).not.toBeInTheDocument()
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
