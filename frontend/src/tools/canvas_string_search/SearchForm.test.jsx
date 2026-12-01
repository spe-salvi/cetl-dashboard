import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import SearchForm from './SearchForm.jsx'

/** Renders the form with spy callbacks and returns them. */
function renderForm(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(<SearchForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />)
  return { onSubmit, onAbort }
}

describe('SearchForm', () => {
  it('renders the inputs with string search selected by default', () => {
    renderForm()
    expect(screen.getByLabelText('Account ID')).toBeInTheDocument()
    expect(screen.getByLabelText('Course SIS IDs')).toBeInTheDocument()
    expect(screen.getByLabelText('Search')).toHaveValue('string')
    expect(screen.getByLabelText('Search string')).toBeInTheDocument()
    expect(screen.getByLabelText('Concurrency')).toHaveValue(20)
    expect(screen.getByRole('button', { name: 'Search' })).toBeEnabled()
  })

  it('requires at least one course SIS ID', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await user.type(screen.getByLabelText('Search string'), 'ohiolink')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(screen.getByText('Enter at least one course SIS ID.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('requires a search string in string mode', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await user.type(screen.getByLabelText('Course SIS IDs'), 'ETH-101')
    await user.type(screen.getByLabelText('Search string'), '   ')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(screen.getByText(/Enter a search string/)).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('splits SIS IDs on newlines and commas and submits a trimmed string search', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await user.type(screen.getByLabelText('Course SIS IDs'), ' ETH-101 ,PHL-212{enter}{enter}THE-300')
    await user.type(screen.getByLabelText('Search string'), '  ohiolink ')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(onSubmit).toHaveBeenCalledTimes(1)
    expect(onSubmit.mock.calls[0][0]).toEqual({
      course_sis_ids: ['ETH-101', 'PHL-212', 'THE-300'],
      search_type: 'string',
      search_string: 'ohiolink',
      concurrency: 20,
    })
  })

  it('submits a library search with no search string and a numeric account id', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await user.type(screen.getByLabelText('Account ID'), ' 7 ')
    await user.type(screen.getByLabelText('Course SIS IDs'), 'ETH-101')
    await user.selectOptions(screen.getByLabelText('Search'), 'library')
    expect(screen.queryByLabelText('Search string')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(onSubmit.mock.calls[0][0]).toEqual({
      course_sis_ids: ['ETH-101'], search_type: 'library', search_string: '', concurrency: 20, account_id: 7,
    })
  })

  it('shows a server-side form error passed back through the setter', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    onSubmit.mockImplementation((payload, setFormError) => setFormError('Server says no'))
    await user.type(screen.getByLabelText('Course SIS IDs'), 'ETH-101')
    await user.type(screen.getByLabelText('Search string'), 'x')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(screen.getByText('Server says no')).toBeInTheDocument()
  })

  it('shows Abort while running and disables inputs', async () => {
    const user = userEvent.setup()
    const { onAbort } = renderForm({ disabled: true, running: true })
    expect(screen.getByRole('button', { name: 'Searching…' })).toBeDisabled()
    expect(screen.getByLabelText('Course SIS IDs')).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalledTimes(1)
  })
})
