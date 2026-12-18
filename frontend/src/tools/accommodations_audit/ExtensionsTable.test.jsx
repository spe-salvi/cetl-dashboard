import { render, screen, fireEvent, within } from '@testing-library/react'
import ExtensionsTable, { describeGrant } from './ExtensionsTable.jsx'

const EXTENSION = {
  user_id: 1, user_name: 'Smith, Jo', sis_user_id: 'S1', course_name: 'Ethics', course_code: 'PHL 212',
  quiz_id: 100, quiz_title: 'Midterm', engine: 'classic', accommodation_type: 'date_extension',
  quiz_due_at: '2026-03-01T04:59:00Z', quiz_lock_at: '2026-03-02T04:59:00Z',
  details: { due_at: '2026-03-04T04:59:00Z', lock_at: '2026-03-05T04:59:00Z', unlock_at: null,
             compared_to_everyone: 'later' },
}
const ATTEMPTS = {
  user_id: 2, user_name: 'Doe, Al', sis_user_id: 'S2', course_name: 'Biology', course_code: 'BIO 101',
  quiz_id: 200, quiz_title: 'Quiz 3', engine: 'new', accommodation_type: 'extra_attempt',
  details: { extra_attempts: 2 },
}
const SECOND = { ...EXTENSION, user_id: 3, user_name: 'Lee, Ann', sis_user_id: 'S3', quiz_title: 'Final' }

/** Renders the table with spy reset and the given rows. */
function setup(rows = [EXTENSION, ATTEMPTS, SECOND]) {
  const onReset = vi.fn()
  render(<ExtensionsTable rows={rows} downloadUrl="/api/accommodations_audit/j/download" onReset={onReset} />)
  return { onReset }
}

describe('ExtensionsTable', () => {
  it('lists each grant in plain language', () => {
    setup()
    const row = screen.getByText('Smith, Jo').closest('tr')
    expect(within(row).getByText('Date extension')).toBeInTheDocument()
    expect(within(row).getByText(/everyone: due/)).toBeInTheDocument()
    const attempts = screen.getByText('Doe, Al').closest('tr')
    expect(within(attempts).getByText('Additional attempts')).toBeInTheDocument()
    expect(within(attempts).getByText('+2 attempts')).toBeInTheDocument()
  })

  it('offers only the two kinds of grant as filters', () => {
    setup()
    const options = within(screen.getByLabelText('Kind')).getAllByRole('option').map(o => o.value)
    expect(options).toEqual(['all', 'date_extension', 'extra_attempt'])
  })

  it('counts rows and students, and filters by kind', () => {
    setup()
    expect(screen.getByText(/3 of 3 rows · 3 students/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Kind'), { target: { value: 'extra_attempt' } })
    expect(screen.queryByText('Smith, Jo')).not.toBeInTheDocument()
    expect(screen.getByText('Doe, Al')).toBeInTheDocument()
  })

  it('filters to date extensions only', () => {
    setup()
    fireEvent.change(screen.getByLabelText('Kind'), { target: { value: 'date_extension' } })
    expect(screen.getByText('Smith, Jo')).toBeInTheDocument()
    expect(screen.getByText('Lee, Ann')).toBeInTheDocument()
    expect(screen.queryByText('Doe, Al')).not.toBeInTheDocument()
  })

  it('filters by text', () => {
    setup()
    fireEvent.change(screen.getByPlaceholderText(/Filter by student/), { target: { value: 'bio' } })
    expect(screen.getByText('Doe, Al')).toBeInTheDocument()
    expect(screen.queryByText('Smith, Jo')).not.toBeInTheDocument()
  })

  it('says so when nobody has an extension or attempts', () => {
    setup([])
    expect(screen.getByText(/No student has a later quiz date or additional attempts/)).toBeInTheDocument()
  })

  it('offers the download and a new report', () => {
    const { onReset } = setup()
    expect(screen.getByRole('link', { name: /Download Excel/ })).toHaveAttribute('href', '/api/accommodations_audit/j/download')
    fireEvent.click(screen.getByRole('button', { name: 'New report' }))
    expect(onReset).toHaveBeenCalled()
  })
})

describe('describeGrant', () => {
  it('describes one extra attempt in the singular', () => {
    expect(describeGrant({ accommodation_type: 'extra_attempt', details: { extra_attempts: 1 } })).toBe('+1 attempt')
  })

  it('notes when the student has no close date but everyone else does', () => {
    const text = describeGrant({ ...EXTENSION, details: { due_at: null, lock_at: null } })
    expect(text).toMatch(/^no close date \(everyone: due /)
  })

  it("names the student's section when its dates were the comparison", () => {
    const text = describeGrant({ ...EXTENSION, details: { ...EXTENSION.details, compared_with: 'section' } })
    expect(text).toMatch(/\(their section: due /)
  })

  it('handles an override with no dates at all', () => {
    expect(describeGrant({ accommodation_type: 'date_extension', details: {} })).toBe('No dates set')
  })
})
