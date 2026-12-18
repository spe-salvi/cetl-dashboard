import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { vi } from 'vitest'
import ActivityPage, { buildParams, formatDuration, shortUser } from './ActivityPage.jsx'

/** Build a minimal fetch Response stand-in. */
function jsonResponse(body, ok = true) {
  return { ok, json: async () => body }
}

const TOOLS = [
  { slug: 'publish_courses', label: 'Publish Courses' },
  { slug: 'delete_inactive', label: 'Delete Inactive Enrollments' },
]

function entry(overrides) {
  return {
    id: 1, at: '2026-12-07T15:04:05.000000+00:00', user: 'EXAMPLE\\jdoe', kind: 'request',
    tool: 'publish_courses', action: 'Started a run', method: 'POST', path: '/api/publish_courses',
    status: 202, outcome: 'ok', duration_ms: 420, job_id: 'j1', detail: '{"term_id":122}',
    ...overrides,
  }
}

const FILTERS = { users: ['EXAMPLE\\jdoe', 'EXAMPLE\\abe'], tools: ['publish_courses', 'cache'] }

/**
 * Route fetches by URL: /filters gets FILTERS; /api/activity gets `pages`
 * in turn (the last one repeats).
 */
function mockApi(pages, directory = { group: null, synced_at: null, members: [] }) {
  let call = 0
  global.fetch = vi.fn(url => {
    if (url.startsWith('/api/activity/filters')) return Promise.resolve(jsonResponse(FILTERS))
    if (url === '/api/directory') return Promise.resolve(jsonResponse(directory))
    const page = pages[Math.min(call, pages.length - 1)]
    call += 1
    return Promise.resolve(page instanceof Error ? jsonResponse({}, false) : jsonResponse(page))
  })
}

/** The query parameters of the last /api/activity list request. */
function lastListParams() {
  const urls = fetch.mock.calls.map(([u]) => u).filter(u => u.startsWith('/api/activity?'))
  return new URLSearchParams(urls[urls.length - 1].split('?')[1])
}

describe('ActivityPage', () => {
  /** Rows show a short user name, the tool's label, the outcome and how long it took. */
  it('lists entries with readable names', async () => {
    mockApi([{ rows: [
      entry({}),
      entry({ id: 2, kind: 'job', action: 'Run failed', outcome: 'failed', status: null,
              duration_ms: 75000, detail: 'Canvas said no' }),
    ], total: 2 }])
    render(<ActivityPage tools={TOOLS} />)

    expect(await screen.findByText('Started a run')).toBeInTheDocument()
    expect(screen.getAllByRole('cell', { name: 'jdoe' })[0]).toHaveAttribute('title', 'EXAMPLE\\jdoe')
    expect(screen.getAllByText('Publish Courses').length).toBeGreaterThan(0)
    expect(screen.getByText('0.4 s')).toBeInTheDocument()
    expect(screen.getByText('1 min 15 s')).toBeInTheDocument()
    expect(within(screen.getByRole('table')).getByText('Failed')).toBeInTheDocument()
    expect(screen.getByText('Canvas said no')).toBeInTheDocument()
    expect(screen.getByText('2 entries')).toBeInTheDocument()
  })

  /** The dropdowns come from the log; tools without a dashboard page get a readable name. */
  it('fills the person and tool filters from the log', async () => {
    mockApi([{ rows: [], total: 0 }])
    render(<ActivityPage tools={TOOLS} />)
    expect(await screen.findByRole('option', { name: 'abe' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Cache' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'Publish Courses' })).toBeInTheDocument()
  })

  /** Once the AD group is loaded, everyone in it is a choice, and names show as display names. */
  it('uses the AD group for people and their names', async () => {
    mockApi([{ rows: [entry({})], total: 1 }], {
      group: 'EXAMPLE\\CETL', synced_at: '2026-12-10T12:00:00+00:00',
      members: [
        { name: 'EXAMPLE\\JDoe', display_name: 'Jane Doe' },
        { name: 'EXAMPLE\\zed', display_name: 'Zoe Zed' },
      ],
    })
    render(<ActivityPage tools={TOOLS} />)
    expect(await screen.findByRole('option', { name: 'Zoe Zed' })).toBeInTheDocument()
    const people = within(screen.getByRole('combobox', { name: 'Person' }))
      .getAllByRole('option').map(o => [o.textContent, o.value])
    expect(people).toEqual([
      ['Everyone', ''], ['abe', 'EXAMPLE\\abe'], ['Jane Doe', 'EXAMPLE\\jdoe'], ['Zoe Zed', 'EXAMPLE\\zed'],
    ])
    expect(await screen.findByRole('cell', { name: 'Jane Doe' })).toHaveAttribute('title', 'EXAMPLE\\jdoe')
  })

  /** Changing a filter reloads with it, and the CSV link carries the same filters. */
  it('sends filters to the API and the CSV link', async () => {
    mockApi([{ rows: [], total: 0 }])
    const user = userEvent.setup()
    render(<ActivityPage tools={TOOLS} />)
    await screen.findByRole('option', { name: 'abe' })

    await user.selectOptions(screen.getByLabelText('Person'), 'EXAMPLE\\abe')
    await user.selectOptions(screen.getByLabelText('Outcome'), 'failed')
    await waitFor(() => expect(lastListParams().get('outcome')).toBe('failed'))
    expect(lastListParams().get('user')).toBe('EXAMPLE\\abe')

    const csv = screen.getByRole('link', { name: 'Download CSV' })
    expect(csv.getAttribute('href')).toContain('outcome=failed')
    expect(screen.getByText('Nothing matches these filters.')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Clear filters' }))
    await waitFor(() => expect(lastListParams().get('outcome')).toBeNull())
  })

  /** "Show more" fetches the next page and adds it below. */
  it('pages with Show more', async () => {
    mockApi([
      { rows: [entry({ id: 3, action: 'first page' })], total: 2 },
      { rows: [entry({ id: 1, action: 'second page' })], total: 2 },
    ])
    const user = userEvent.setup()
    render(<ActivityPage tools={TOOLS} />)
    await screen.findByText('first page')

    await user.click(screen.getByRole('button', { name: /show more \(1 left\)/i }))
    expect(await screen.findByText('second page')).toBeInTheDocument()
    expect(screen.getByText('first page')).toBeInTheDocument()
    expect(lastListParams().get('offset')).toBe('1')
    expect(screen.queryByRole('button', { name: /show more/i })).not.toBeInTheDocument()
  })

  it('shows an error with a retry', async () => {
    mockApi([new Error('down'), { rows: [entry({})], total: 1 }])
    const user = userEvent.setup()
    render(<ActivityPage tools={TOOLS} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load the activity log.')
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Started a run')).toBeInTheDocument()
  })
})

describe('helpers', () => {
  it('shortUser drops the domain', () => {
    expect(shortUser('EXAMPLE\\JAdmin')).toBe('JAdmin')
    expect(shortUser('jdoe@example.edu')).toBe('jdoe@example.edu')
    expect(shortUser(null)).toBe('—')
  })

  it('formatDuration', () => {
    expect(formatDuration(null)).toBe('')
    expect(formatDuration(420)).toBe('0.4 s')
    expect(formatDuration(42000)).toBe('42 s')
    expect(formatDuration(120000)).toBe('2 min')
  })

  /** "To" is inclusive: the request asks for everything before the following local midnight. */
  it('buildParams turns local dates into a UTC range', () => {
    const params = buildParams({ user: '', tool: 'x', outcome: '', from: '2026-12-01', to: '2026-12-07', search: ' 122 ' })
    expect(params.get('tool')).toBe('x')
    expect(params.get('q')).toBe('122')
    expect(params.get('since')).toBe(new Date(2026, 11, 1).toISOString())
    expect(params.get('until')).toBe(new Date(2026, 11, 8).toISOString())
    expect(params.has('user')).toBe(false)
  })
})
