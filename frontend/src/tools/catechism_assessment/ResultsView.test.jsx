import { render, screen, fireEvent, within } from '@testing-library/react'
import ResultsView from './ResultsView.jsx'
import ProgressView from './ProgressView.jsx'

const EXAM = {
  unlock_at_local: 'Sun Sep 6, 2026 12:00 AM', due_at_local: 'Sat Sep 12, 2026 11:59 PM',
  lock_at_local: 'Sat Sep 12, 2026 11:59 PM',
}
const ROWS = {
  term: { id: 121, name: '2026-2027 - Fall' },
  dates: {
    main: { exam1: { open: '2026-09-06', close: '2026-09-12' }, exam2: { open: '2026-11-08', close: '2026-11-14' } },
    gaming: { exam1: { open: '2026-09-06', close: '2026-09-12' }, exam2: { open: '2026-11-08', close: '2026-11-18' } },
  },
  blueprints: [
    { course_id: 10, name: 'Foundations of Catholicism Blueprint', course_code: 'BP-THE-101',
      url: 'https://canvas.test/courses/10', sections_this_term: 23, unsynced_changes: 2,
      last_sync_local: 'Tue Aug 25, 2026 8:59 AM', exam1: EXAM, exam2: null,
      issues: ['2 unsynced changes: sync the blueprint'] },
    { course_id: 11, name: 'THE-110-OL Spring BluePrint', course_code: 'THE-110-OL Spring BluePrint',
      url: '', sections_this_term: 0, unsynced_changes: 0, last_sync_local: '',
      exam1: EXAM, exam2: EXAM, issues: [] },
  ],
  sections: [
    { course_id: 20, course_code: 'THE-101-A', sis_course_id: '202610-THE-101-A', name: 'F', published: true,
      url: 'https://canvas.test/courses/20', blueprint: 'BP-THE-101', module_after: 'Week 2',
      exam1: EXAM, exam2: null, issues: ["3 'Catechism Assessment Information' pages: keep one, delete 2"] },
    { course_id: 21, course_code: 'THE-101-B', sis_course_id: '202610-THE-101-B', name: 'F', published: false,
      url: 'https://canvas.test/courses/21', blueprint: 'BP-THE-101', module_after: '', exam1: null,
      exam2: null, issues: [] },
    { course_id: 22, course_code: 'THE-115-GA-1', sis_course_id: '', name: 'GA', published: true,
      campus: 'gaming', url: '', blueprint: '', module_after: '', exam1: null, exam2: null,
      issues: ['Not associated with a Catechism Assessment blueprint'] },
  ],
}

/** Renders the results with spies; returns the reset spy. */
function renderResults(props = {}) {
  const onReset = vi.fn()
  render(<ResultsView rows={ROWS} downloadUrl="/api/catechism_assessment/j/download" onReset={onReset} {...props} />)
  return onReset
}

describe('ResultsView', () => {
  it('shows the term, both tables and the download', () => {
    const onReset = renderResults()
    expect(screen.getByRole('heading', { name: 'Catechism Assessment: 2026-2027 - Fall' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '↓ Download Excel' }))
      .toHaveAttribute('href', '/api/catechism_assessment/j/download')
    fireEvent.click(screen.getByRole('button', { name: 'New review' }))
    expect(onReset).toHaveBeenCalled()
  })

  it('says when the review read Canvas Test, and nothing on Live', () => {
    const { unmount } = render(<ResultsView rows={{ ...ROWS, instance: { key: 'test', label: 'Test', host: 'school.test.instructure.com' } }} onReset={() => {}} />)
    expect(screen.getByRole('note')).toHaveTextContent('Canvas Test (school.test.instructure.com)')
    unmount()
    renderResults({ rows: { ...ROWS, instance: { key: 'live', label: 'Live' } } })
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
  })

  it('lists the dates checked for each campus', () => {
    renderResults()
    const expected = screen.getByRole('list', { name: 'Dates checked' })
    expect(expected).toHaveTextContent('Main campus & online: Exam 1 Sep 6 – Sep 12, Exam 2 Nov 8 – Nov 14')
    expect(expected).toHaveTextContent('Gaming, Austria: Exam 1 Sep 6 – Sep 12, Exam 2 Nov 8 – Nov 18')
  })

  it('lists blueprint dates, sync and issues, and marks unused blueprints', () => {
    renderResults()
    const [blueprintTable] = screen.getAllByRole('table')
    const bpRow = within(blueprintTable).getByRole('link', { name: 'BP-THE-101' }).closest('tr')
    expect(bpRow).toHaveTextContent('23 sections')
    expect(bpRow).toHaveTextContent('Sat Sep 12, 2026 11:59 PM')
    expect(bpRow).toHaveTextContent('not found')
    expect(bpRow).toHaveTextContent('2 unsynced')
    expect(bpRow).toHaveTextContent('2 unsynced changes: sync the blueprint')
    const unused = within(blueprintTable).getByText('THE-110-OL Spring BluePrint', { selector: 'span' }).closest('tr')
    expect(unused).toHaveTextContent('Not used this term')
    expect(unused).toHaveTextContent('OK')
  })

  it('shows only sections with issues until the box is cleared', () => {
    renderResults()
    expect(screen.getByText('2 of 3 sections')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'THE-101-B' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByLabelText('Only sections with issues'))
    expect(screen.getByText('3 of 3 sections')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'THE-101-B' }).closest('tr')).toHaveTextContent('unpublished')
  })

  it('filters sections by text', () => {
    renderResults()
    fireEvent.change(screen.getByLabelText('Filter sections'), { target: { value: 'ga-1' } })
    expect(screen.getByText('1 of 3 sections')).toBeInTheDocument()
    expect(screen.getByText('THE-115-GA-1').closest('tr')).toHaveTextContent('Gaming, Austria')
    fireEvent.change(screen.getByLabelText('Filter sections'), { target: { value: 'zzz' } })
    expect(screen.getByText('No sections match.')).toBeInTheDocument()
  })

  it('shows warnings and empty states', () => {
    renderResults({ rows: { term: null, blueprints: [], sections: [] }, warnings: ['Could not read X'] })
    expect(screen.getByRole('status')).toHaveTextContent('Could not read X')
    expect(screen.getByText('No Catechism blueprints were found.')).toBeInTheDocument()
    expect(screen.getByText('No THE-101/110/115 sections in this term.')).toBeInTheDocument()
  })
})

describe('ProgressView', () => {
  it('shows progress, then the counts', () => {
    const progress = { completed: 3, total: 10, pct: 30, desc: 'Checking sections' }
    const { rerender } = render(<ProgressView progress={progress} stats={null} error={null} onReset={() => {}} />)
    expect(screen.getByText('Checking sections')).toBeInTheDocument()
    expect(screen.getByText('3 / 10')).toBeInTheDocument()
    rerender(<ProgressView progress={progress} error={null} onReset={() => {}}
      stats={{ blueprints: 9, blueprints_with_issues: 2, sections: 56, sections_with_issues: 29,
               sections_unassociated: 3, failed: 1 }} />)
    expect(screen.getByText('Review complete')).toBeInTheDocument()
    expect(screen.getByText('29 / 56')).toBeInTheDocument()
    expect(screen.getByText('sections not associated')).toBeInTheDocument()
    expect(screen.getByText('could not be read')).toBeInTheDocument()
  })

  it('shows the error with Start over', () => {
    const onReset = vi.fn()
    render(<ProgressView progress={{ completed: 0, total: 0, pct: 0 }} stats={null}
      error="Term 9 was not found in Canvas." onReset={onReset} />)
    expect(screen.getByText('Term 9 was not found in Canvas.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '← Start over' }))
    expect(onReset).toHaveBeenCalled()
  })
})

describe('shortDate', () => {
  it('formats ISO dates without time zone shifts', async () => {
    const { shortDate } = await import('./ResultsView.jsx')
    expect(shortDate('2026-09-06')).toBe('Sep 6')
    expect(shortDate('2027-01-31')).toBe('Jan 31')
    expect(shortDate('')).toBe('?')
  })
})
