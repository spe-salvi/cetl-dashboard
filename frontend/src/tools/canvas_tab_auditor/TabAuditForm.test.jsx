import { render, screen, act } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import TabAuditForm from './TabAuditForm.jsx'
import { stubFetchWithTerms, pickTerm } from '../../test/terms.js'

/** Renders the form with spy callbacks and returns them. */
function renderForm(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(<TabAuditForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />)
  return { onSubmit, onAbort }
}

beforeEach(() => {
  stubFetchWithTerms()
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('TabAuditForm', () => {
  it('renders the tool name and term picker with a Run audit button', async () => {
    renderForm()
    expect(screen.getByLabelText('Tool / tab name')).toBeInTheDocument()
    expect(screen.getByLabelText('Terms')).toBeInTheDocument()
    expect(await screen.findByRole('option', { name: 'Spring 2027' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Run audit' })).toBeEnabled()
  })

  it('requires a tool name', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await pickTerm('Spring 2026', 'Terms')
    await user.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(screen.getByText('Enter a tool/tab name to search for.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('requires at least one term', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await user.type(screen.getByLabelText('Tool / tab name'), 'Zoom')
    await user.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(screen.getByText('Pick at least one term.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it.each(['abc', '117, x', '0', '1.5'])('rejects the typed fallback term ID list %j', async (terms) => {
    stubFetchWithTerms({ terms: null })
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await screen.findByText(/Couldn't load the term list/)
    await user.type(screen.getByLabelText('Tool / tab name'), 'Zoom')
    await user.type(screen.getByLabelText('Terms'), terms)
    await user.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(screen.getByText(/positive whole numbers/)).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('submits a trimmed tool name, numeric term IDs, and default concurrency', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await user.type(screen.getByLabelText('Tool / tab name'), '  LockDown Browser ')
    await pickTerm('Spring 2026', 'Terms')
    await pickTerm('Fall 2026', 'Terms')
    await user.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(onSubmit).toHaveBeenCalledTimes(1)
    expect(onSubmit.mock.calls[0][0]).toEqual({
      tool_name: 'LockDown Browser', term_ids: [117, 120], concurrency: 20,
    })
  })

  it('hides concurrency until advanced options are opened, then submits it as a number', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    expect(screen.queryByLabelText('Concurrency')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /show advanced options/i }))
    const concurrency = screen.getByLabelText('Concurrency')
    await user.clear(concurrency)
    await user.type(concurrency, '5')
    await user.type(screen.getByLabelText('Tool / tab name'), 'Zoom')
    await pickTerm('Spring 2026', 'Terms')
    await user.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(onSubmit.mock.calls[0][0].concurrency).toBe(5)
  })

  it('rejects a blank concurrency value', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await user.click(screen.getByRole('button', { name: /show advanced options/i }))
    await user.clear(screen.getByLabelText('Concurrency'))
    await user.type(screen.getByLabelText('Tool / tab name'), 'Zoom')
    await pickTerm('Spring 2026', 'Terms')
    await user.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(screen.getByText('Concurrency must be between 1 and 100.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('shows a server validation message passed back through setFormError', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await user.type(screen.getByLabelText('Tool / tab name'), 'Zoom')
    await pickTerm('Spring 2026', 'Terms')
    await user.click(screen.getByRole('button', { name: 'Run audit' }))
    const setFormError = onSubmit.mock.calls[0][1]
    act(() => setFormError('Input should be less than or equal to 100'))
    expect(screen.getByText('Input should be less than or equal to 100')).toBeInTheDocument()
  })

  it('disables inputs and shows Abort while running', async () => {
    const user = userEvent.setup()
    const { onAbort } = renderForm({ disabled: true, running: true })
    expect(screen.getByLabelText('Tool / tab name')).toBeDisabled()
    expect(screen.getByLabelText('Terms')).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Running…' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalledTimes(1)
  })

  it('has no Abort button when idle', () => {
    renderForm()
    expect(screen.queryByRole('button', { name: 'Abort' })).not.toBeInTheDocument()
  })
})
