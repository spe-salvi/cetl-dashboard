import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import SegmentList from './SegmentList.jsx'

/** Download-URL builder matching the hook's shape. */
const urlFor = (label) => `/api/readygo_feed/job-1/segments/${label}/download`
const changesUrlFor = (label) => `/api/readygo_feed/job-1/segments/${label}/changes`

describe('SegmentList', () => {
  it('lists each segment with its description, count and CSV link', () => {
    render(<SegmentList
      segments={[{ label: 'grad_ol_one', count: 2 }, { label: 'ol_long', count: 5 }]}
      segmentDownloadUrl={urlFor}
      onReset={() => {}}
    />)
    expect(screen.getByText('2 segments · 7 courses total')).toBeInTheDocument()
    expect(screen.getByText('grad_ol_one')).toBeInTheDocument()
    expect(screen.getByText(/Graduate courses, first 8-week session/)).toBeInTheDocument()
    const links = screen.getAllByRole('link', { name: /CSV/ })
    expect(links.map(a => a.getAttribute('href'))).toEqual([urlFor('grad_ol_one'), urlFor('ol_long')])
  })

  it('shows a dash for an unknown segment label', () => {
    render(<SegmentList segments={[{ label: 'mystery', count: 1, added: 0, removed: 0 }]} segmentDownloadUrl={urlFor} segmentChangesUrl={changesUrlFor} comparedWith={{ run_at: '2026-12-01T15:00:00Z' }} onReset={() => {}} />)
    expect(screen.getByText('—')).toBeInTheDocument()
    expect(screen.getByText('1 segment · 1 course total')).toBeInTheDocument()
  })

  it('shows an empty message when there are no segments', () => {
    render(<SegmentList segments={[]} segmentDownloadUrl={urlFor} onReset={() => {}} />)
    expect(screen.getByText('No segments were produced.')).toBeInTheDocument()
  })

  it('calls onReset from the New run button', async () => {
    const onReset = vi.fn()
    render(<SegmentList segments={[]} segmentDownloadUrl={urlFor} onReset={onReset} />)
    await userEvent.click(screen.getByRole('button', { name: 'New run' }))
    expect(onReset).toHaveBeenCalled()
  })

  it('offers no changes files on the first run of a term', () => {
    render(<SegmentList
      segments={[{ label: 'grad_ol_one', count: 2, added: null, removed: null }]}
      segmentDownloadUrl={urlFor}
      segmentChangesUrl={changesUrlFor}
      comparedWith={null}
      onReset={() => {}}
    />)
    expect(screen.getByText('First run of this term: no changes files yet.')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Changes/ })).not.toBeInTheDocument()
  })

  it('shows change counts and a changes link per segment on a rerun', () => {
    render(<SegmentList
      segments={[
        { label: 'grad_ol_one', count: 2, added: 3, removed: 1 },
        { label: 'ol_long', count: 5, added: 0, removed: 0 },
      ]}
      segmentDownloadUrl={urlFor}
      segmentChangesUrl={changesUrlFor}
      comparedWith={{ run_at: '2026-12-01T15:00:00Z' }}
      onReset={() => {}}
    />)
    expect(screen.getByText(/Changes are since the previous run of this term/)).toBeInTheDocument()
    expect(screen.getByLabelText('3 added, 1 removed')).toHaveTextContent('+3 / −1')
    const links = screen.getAllByRole('link', { name: /Changes/ })
    expect(links.map(a => a.getAttribute('href'))).toEqual([changesUrlFor('grad_ol_one'), changesUrlFor('ol_long')])
  })
})
