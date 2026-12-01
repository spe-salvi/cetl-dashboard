import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import PublishForm from './PublishForm.jsx'

const TERMS = [
  { id: 1, name: 'Fall 2026', start_at: '2026-08-24T00:00:00Z' },
  { id: 2, name: 'Spring 2027', start_at: null },
]

/** Replaces fetch so the form's term-list request gets a canned response. */
function mockTermsFetch({ ok = true, body = TERMS } = {}) {
  const fetchMock = vi.fn().mockResolvedValue({ ok, json: async () => body })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

/** Renders the form with spy callbacks and returns them. */
function renderForm(props = {}) {
  const onSubmit = vi.fn()
  const onAbort = vi.fn()
  render(
    <PublishForm onSubmit={onSubmit} onAbort={onAbort} disabled={false} running={false} {...props} />,
  )
  return { onSubmit, onAbort }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('PublishForm', () => {
  it('loads the term list from the terms endpoint into the dropdown', async () => {
    const fetchMock = mockTermsFetch()
    renderForm()
    expect(await screen.findByRole('option', { name: 'Fall 2026' })).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith('/api/terms')
    expect(screen.getByRole('option', { name: 'Spring 2027' })).toBeInTheDocument()
  })

  it('defaults to a dry run with a Preview button', async () => {
    mockTermsFetch()
    renderForm()
    expect(screen.getByRole('checkbox', { name: /dry run/i })).toBeChecked()
    expect(screen.getByRole('button', { name: 'Preview' })).toBeInTheDocument()
  })

  it('blocks submit until a term is selected', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await user.click(screen.getByRole('button', { name: 'Preview' }))
    expect(screen.getByText('Select a term, or switch to entering a term name.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('submits the selected term id with default options', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await screen.findByRole('option', { name: /Fall 2026/ })
    await user.selectOptions(screen.getByLabelText('Term'), '1')
    await user.click(screen.getByRole('button', { name: 'Preview' }))
    expect(onSubmit).toHaveBeenCalledTimes(1)
    expect(onSubmit.mock.calls[0][0]).toEqual({
      action: 'publish', modality: 'all', dry_run: true, concurrency: 20, term_id: 1,
    })
  })

  it('submits a trimmed term name, account id and chosen options', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await user.type(screen.getByLabelText('Account ID'), ' 7 ')
    await user.click(screen.getByRole('button', { name: /enter the term name/i }))
    await user.type(screen.getByLabelText('Term'), '  Fall 2026 ')
    await user.selectOptions(screen.getByLabelText('Action'), 'unpublish')
    await user.selectOptions(screen.getByLabelText('Modality'), 'online')
    await user.click(screen.getByRole('checkbox', { name: /dry run/i }))
    await user.click(screen.getByRole('button', { name: 'Unpublish courses' }))
    expect(onSubmit.mock.calls[0][0]).toEqual({
      action: 'unpublish', modality: 'online', dry_run: false, concurrency: 20,
      term_name: 'Fall 2026', account_id: 7,
    })
  })

  it('requires a term name when entering one manually', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await user.click(screen.getByRole('button', { name: /enter the term name/i }))
    await user.click(screen.getByRole('button', { name: 'Preview' }))
    expect(screen.getByText('Enter a term name.')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('rejects out-of-range concurrency', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    const { onSubmit } = renderForm()
    await screen.findByRole('option', { name: /Fall 2026/ })
    await user.selectOptions(screen.getByLabelText('Term'), '1')
    const concurrency = screen.getByLabelText('Concurrency')
    await user.clear(concurrency)
    await user.type(concurrency, '99')
    await user.click(screen.getByRole('button', { name: 'Preview' }))
    // The browser's own min/max check blocks submit before the JS range check runs.
    expect(concurrency).toBeInvalid()
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('shows a fallback hint when the term list cannot load', async () => {
    mockTermsFetch({ ok: false })
    renderForm()
    expect(await screen.findByText(/couldn't load the term list/i)).toBeInTheDocument()
    expect(screen.getByPlaceholderText('Term ID, e.g. 122')).toBeInTheDocument()
  })

  it('warns before a real write, with action-specific text', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    renderForm()
    expect(screen.queryByText(/visible to students/)).not.toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: /dry run/i }))
    expect(screen.getByText(/visible to students/)).toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('Action'), 'unpublish')
    expect(screen.getByText(/student submissions/)).toBeInTheDocument()
  })

  it('shows Abort while running and disables inputs', async () => {
    mockTermsFetch()
    const user = userEvent.setup()
    const { onAbort } = renderForm({ disabled: true, running: true })
    expect(screen.getByRole('button', { name: 'Running…' })).toBeDisabled()
    expect(screen.getByLabelText('Action')).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Abort' }))
    expect(onAbort).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(screen.getByLabelText('Term')).toBeDisabled())
  })
})
