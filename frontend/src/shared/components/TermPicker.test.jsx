import { useState } from 'react'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import TermPicker from './TermPicker.jsx'

const TERMS = [
  { id: 122, name: 'Spring 2027', start_at: '2027-01-10T00:00:00Z' },
  { id: 120, name: 'Fall 2026', start_at: '2026-08-20T00:00:00Z' },
]

/** Stubs fetch: /api/terms answers with `terms`, and each call's URL is recorded. */
function mockTerms(terms = TERMS, { ok = true } = {}) {
  const fetchMock = vi.fn().mockResolvedValue({ ok, status: ok ? 200 : 500, json: async () => terms })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

/** Renders the picker with real state, plus an Account ID box, and reports each change. */
function Harness({ multiple = false, initial, onValue = () => {}, ...props }) {
  const [value, setValue] = useState(initial ?? (multiple ? [] : ''))
  const [accountId, setAccountId] = useState('')
  return (
    <>
      <label htmlFor="acct">Account ID</label>
      <input id="acct" value={accountId} onChange={e => setAccountId(e.target.value)} />
      <label htmlFor="term">Term</label>
      <TermPicker
        id="term"
        value={value}
        onChange={v => { setValue(v); onValue(v) }}
        multiple={multiple}
        accountId={accountId}
        {...props}
      />
    </>
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('TermPicker (single)', () => {
  /** Term names are shown, and picking one reports its numeric ID as a string. */
  it('shows names and reports the picked ID', async () => {
    const fetchMock = mockTerms()
    const onValue = vi.fn()
    render(<Harness onValue={onValue} />)
    await screen.findByRole('option', { name: 'Spring 2027' })
    expect(fetchMock).toHaveBeenCalledWith('/api/terms')
    await userEvent.selectOptions(screen.getByLabelText('Term'), 'Spring 2027')
    expect(onValue).toHaveBeenLastCalledWith('122')
  })

  /** While loading, the select is disabled and says so. */
  it('is disabled while the list loads', () => {
    vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})))
    render(<Harness />)
    expect(screen.getByLabelText('Term')).toBeDisabled()
    expect(screen.getByRole('option', { name: 'Loading terms…' })).toBeInTheDocument()
  })

  /** An emptyOption label replaces "Select a term…" for forms where blank is allowed. */
  it('uses the emptyOption label for the blank choice', async () => {
    mockTerms()
    render(<Harness emptyOption="All terms" />)
    expect(await screen.findByRole('option', { name: 'All terms' })).toBeInTheDocument()
  })

  /** Two terms with the same name get their IDs added so they can be told apart. */
  it('adds the ID to duplicate names', async () => {
    mockTerms([{ id: 118, name: 'Summer 2025' }, { id: 120, name: 'Summer 2025' }, { id: 5, name: 'Fall 2025' }])
    render(<Harness />)
    expect(await screen.findByRole('option', { name: 'Summer 2025 (ID 118)' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Summer 2025 (ID 120)' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Fall 2025' })).toBeInTheDocument()
  })

  /** A numeric Account ID reloads the list for that account. */
  it('reloads for a typed account ID', async () => {
    const fetchMock = mockTerms()
    render(<Harness />)
    await screen.findByRole('option', { name: 'Spring 2027' })
    await userEvent.type(screen.getByLabelText('Account ID'), '55')
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/terms?account_id=55'))
  })

  /** A non-numeric Account ID is ignored rather than sent. */
  it('ignores a non-numeric account ID', async () => {
    const fetchMock = mockTerms()
    render(<Harness />)
    await screen.findByRole('option', { name: 'Spring 2027' })
    await userEvent.type(screen.getByLabelText('Account ID'), 'abc')
    await new Promise(r => setTimeout(r, 20))
    expect(fetchMock.mock.calls.every(([url]) => url === '/api/terms')).toBe(true)
  })

  /** A pick that isn't in the reloaded list is cleared. */
  it('clears a pick that is not in the loaded list', async () => {
    mockTerms()
    const onValue = vi.fn()
    render(<Harness initial="999" onValue={onValue} />)
    await screen.findByRole('option', { name: 'Spring 2027' })
    expect(onValue).toHaveBeenCalledWith('')
  })

  /** If the list fails to load, a text box for the ID takes its place. */
  it('falls back to typing the term ID', async () => {
    mockTerms([], { ok: false })
    const onValue = vi.fn()
    render(<Harness onValue={onValue} />)
    expect(await screen.findByText(/Couldn't load the term list/)).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Term'), '122')
    expect(onValue).toHaveBeenLastCalledWith('122')
  })

  /** A custom endpoint is used instead of /api/terms. */
  it('uses a custom endpoint', async () => {
    const fetchMock = mockTerms()
    render(<Harness endpoint="/api/gk_student_activity/terms" />)
    await screen.findByRole('option', { name: 'Spring 2027' })
    expect(fetchMock).toHaveBeenCalledWith('/api/gk_student_activity/terms')
  })
})

describe('TermPicker (multiple)', () => {
  /** Picking terms adds chips and removes them from the dropdown; × takes one back out. */
  it('adds and removes terms', async () => {
    mockTerms()
    const onValue = vi.fn()
    render(<Harness multiple onValue={onValue} />)
    await screen.findByRole('option', { name: 'Spring 2027' })

    await userEvent.selectOptions(screen.getByLabelText('Term'), 'Spring 2027')
    await userEvent.selectOptions(screen.getByLabelText('Term'), 'Fall 2026')
    expect(onValue).toHaveBeenLastCalledWith(['122', '120'])

    const chips = screen.getByRole('list', { name: 'Selected terms' })
    expect(within(chips).getByText('Spring 2027')).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'All terms added' })).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Remove Spring 2027' }))
    expect(onValue).toHaveBeenLastCalledWith(['120'])
    expect(screen.getByRole('option', { name: 'Spring 2027' })).toBeInTheDocument()
  })

  /** The fallback text box splits comma-separated IDs into a list. */
  it('falls back to comma-separated IDs', async () => {
    mockTerms([], { ok: false })
    const onValue = vi.fn()
    render(<Harness multiple onValue={onValue} />)
    await screen.findByText(/Couldn't load the term list/)
    await userEvent.type(screen.getByLabelText('Term'), '120, 122')
    expect(onValue).toHaveBeenLastCalledWith(['120', '122'])
  })
})
