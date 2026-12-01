import { useState } from 'react'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import SetupForm from './SetupForm.jsx'

const TERMS = [
  { id: 3, name: 'Fall 2099', sis_term_id: '209910', current: false },
  { id: 2, name: 'Fall 2026', sis_term_id: '202610', current: true },
]
const COURSE = {
  id: 10, name: 'World History', sis_course_id: '202610-HST-106-A', course_code: 'HST-106',
  workflow_state: 'available', term: 'Fall 2026', total_students: 3,
}
const COURSE_B = { ...COURSE, id: 11, sis_course_id: '202610-HST-106-B' }
const ASSIGNMENTS = {
  match: null,
  options: [
    { id: 20, name: 'Paper 1', due_at: null, published: true, uploadable: true, problem: null },
    { id: 21, name: 'Discussion', due_at: null, published: true, uploadable: false,
      problem: 'Assignment does not accept file uploads' },
  ],
}
const STUDENTS = {
  match: null,
  options: [
    { id: 1, name: 'Ann Able', sortable_name: 'Able, Ann', sis_user_id: 'S1', login_id: 'aable' },
    { id: 2, name: 'Bob Brown', sortable_name: 'Brown, Bob', sis_user_id: 'S2', login_id: 'bbrown' },
  ],
}
const PREVIEW = {
  assignment: { id: 20, name: 'Paper 1', html_url: null },
  student_count: 2,
  targets: [STUDENTS.options[0]],
  already_submitted: [],
  omitted: [STUDENTS.options[1]],
}

const ok = body => ({ ok: true, status: 200, json: async () => body })
const fail = (status, detail) => ({ ok: false, status, json: async () => ({ detail }) })

/** Routes the form's requests to canned answers; `overrides` replaces any of them. */
function mockApi(overrides = {}) {
  const answers = {
    terms: ok(TERMS),
    courses: ok({ match: COURSE, options: [COURSE] }),
    assignments: ok(ASSIGNMENTS),
    students: ok(STUDENTS),
    preview: ok(PREVIEW),
    ...overrides,
  }
  const fetchMock = vi.fn(async url => {
    if (url.endsWith('/terms')) return answers.terms
    if (url.includes('/assignments')) return answers.assignments
    if (url.includes('/students')) return answers.students
    if (url.endsWith('/preview')) return answers.preview
    if (url.includes('/courses')) return answers.courses
    throw new Error(`unexpected ${url}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

/** Renders the form with the preview state the page would normally own. */
function renderForm({ running = false } = {}) {
  const onUpload = vi.fn()
  function Harness() {
    const [preview, setPreview] = useState(null)
    return (
      <SetupForm preview={preview} onPreviewed={setPreview} onSelectionChange={() => setPreview(null)}
        onUpload={onUpload} onAbort={vi.fn()} running={running} />
    )
  }
  render(<Harness />)
  return { onUpload }
}

/** Searches for HST-106 and waits until the course is picked and its lists are loaded. */
async function pickCourse(user) {
  await user.type(screen.getByLabelText('SIS ID, course code or name'), 'HST-106')
  await user.click(screen.getByRole('button', { name: 'Search' }))
  await screen.findByRole('button', { name: /Paper 1/ })
  await screen.findByRole('button', { name: /Able, Ann/ })
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('SetupForm', () => {
  it('loads terms and preselects the current one', async () => {
    mockApi()
    renderForm()
    await waitFor(() => expect(screen.getByLabelText('Term')).toHaveValue('2'))
    expect(screen.getByRole('option', { name: 'Fall 2099 (209910)' })).toBeInTheDocument()
  })

  it('searches courses in the selected term and picks a clear match', async () => {
    const fetchMock = mockApi()
    const user = userEvent.setup()
    renderForm()
    await waitFor(() => expect(screen.getByLabelText('Term')).toHaveValue('2'))
    await pickCourse(user)
    const urls = fetchMock.mock.calls.map(([url]) => url)
    expect(urls).toContain('/api/upload_blanks/courses?query=HST-106&term_id=2')
    expect(screen.getByText('202610-HST-106-A — World History')).toBeInTheDocument()
    expect(urls).toContain('/api/upload_blanks/courses/10/assignments')
  })

  it('lists several courses to pick from when the search is ambiguous', async () => {
    mockApi({ courses: ok({ match: null, options: [COURSE, COURSE_B] }) })
    const user = userEvent.setup()
    renderForm()
    await user.type(screen.getByLabelText('SIS ID, course code or name'), 'history')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('2 matching courses — pick one:')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: /HST-106-B/ }))
    expect(screen.getByText('202610-HST-106-B — World History')).toBeInTheDocument()
  })

  it('shows a course search error as text', async () => {
    mockApi({ courses: fail(422, 'Type at least 3 characters to search for a course.') })
    const user = userEvent.setup()
    renderForm()
    await user.type(screen.getByLabelText('SIS ID, course code or name'), 'hs')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('Type at least 3 characters to search for a course.')).toBeInTheDocument()
  })

  it("marks assignments that can't take a PDF and doesn't let you pick them", async () => {
    mockApi()
    const user = userEvent.setup()
    renderForm()
    await pickCourse(user)
    const discussion = screen.getByRole('button', { name: /Discussion/ })
    expect(discussion).toHaveAttribute('aria-disabled', 'true')
    expect(within(discussion).getByText('no file uploads')).toBeInTheDocument()
    await user.click(discussion)
    expect(screen.getByRole('button', { name: 'Preview' })).toBeDisabled()
  })

  it('previews with the omitted students and shows the confirmation', async () => {
    const fetchMock = mockApi()
    const user = userEvent.setup()
    renderForm()
    await pickCourse(user)
    await user.click(screen.getByRole('button', { name: /Paper 1/ }))
    await user.click(screen.getByRole('button', { name: /Brown, Bob/ }))
    expect(within(screen.getByLabelText('Omitted students')).getByText('Brown, Bob')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Preview' }))
    const previewCall = fetchMock.mock.calls.find(([url]) => url.endsWith('/preview'))
    expect(JSON.parse(previewCall[1].body)).toEqual({ course_id: 10, assignment_id: 20, omit_ids: [2] })
    expect(await screen.findByText(/This submits a blank PDF on behalf of/)).toBeInTheDocument()
  })

  it('only uploads after UPLOAD is typed, sending the previewed students', async () => {
    mockApi()
    const user = userEvent.setup()
    const { onUpload } = renderForm()
    await pickCourse(user)
    await user.click(screen.getByRole('button', { name: /Paper 1/ }))
    await user.click(screen.getByRole('button', { name: /Brown, Bob/ }))
    await user.click(screen.getByRole('button', { name: 'Preview' }))

    const upload = await screen.findByRole('button', { name: 'Upload 1 blank' })
    expect(upload).toBeDisabled()
    await user.type(screen.getByLabelText('Type UPLOAD to confirm'), 'upload')
    expect(upload).toBeEnabled()
    await user.click(upload)
    expect(onUpload).toHaveBeenCalledWith(
      { course_id: 10, assignment_id: 20, omit_ids: [2], student_ids: [1] }, expect.any(Function),
    )
  })

  it('clears the preview when the choices change', async () => {
    mockApi()
    const user = userEvent.setup()
    renderForm()
    await pickCourse(user)
    await user.click(screen.getByRole('button', { name: /Paper 1/ }))
    await user.click(screen.getByRole('button', { name: 'Preview' }))
    await screen.findByLabelText('Type UPLOAD to confirm')
    await user.click(screen.getByRole('button', { name: /Able, Ann/ }))
    expect(screen.queryByLabelText('Type UPLOAD to confirm')).not.toBeInTheDocument()
  })

  it('says so when nobody needs a blank', async () => {
    mockApi({ preview: ok({ ...PREVIEW, targets: [] }) })
    const user = userEvent.setup()
    renderForm()
    await pickCourse(user)
    await user.click(screen.getByRole('button', { name: /Paper 1/ }))
    await user.click(screen.getByRole('button', { name: 'Preview' }))
    expect(await screen.findByText(/Nobody needs a blank/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Upload/ })).not.toBeInTheDocument()
  })

  it('shows a preview error (422 list detail) as text', async () => {
    mockApi({ preview: fail(422, [{ msg: 'Assignment does not accept file uploads' }]) })
    const user = userEvent.setup()
    renderForm()
    await pickCourse(user)
    await user.click(screen.getByRole('button', { name: /Paper 1/ }))
    await user.click(screen.getByRole('button', { name: 'Preview' }))
    expect(await screen.findByText('Assignment does not accept file uploads')).toBeInTheDocument()
  })
})
