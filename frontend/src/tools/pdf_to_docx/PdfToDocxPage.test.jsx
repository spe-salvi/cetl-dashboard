import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import PdfToDocxPage, { filenameFromDisposition, errorMessage } from './PdfToDocxPage.jsx'

const PICKER_LABEL = 'Drag & drop or click to select a PDF'

/** Builds a File object with the given name and content. */
function makeFile(name, content = '%PDF-1.4 fake', type = 'application/pdf') {
  return new File([content], name, { type })
}

/** Builds a fetch Response-like object for a successful DOCX download. */
function docxResponse(disposition) {
  return {
    ok: true,
    status: 200,
    headers: { get: (h) => (h.toLowerCase() === 'content-disposition' ? disposition : null) },
    blob: async () => new Blob(['docx']),
  }
}

/** Builds a fetch Response-like object for an error with a JSON body. */
function errorResponse(status, body) {
  return { ok: false, status, json: async () => body }
}

let clickedDownloads

beforeEach(() => {
  clickedDownloads = []
  vi.stubGlobal('URL', { ...URL, createObjectURL: vi.fn(() => 'blob:fake'), revokeObjectURL: vi.fn() })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function click() {
    clickedDownloads.push(this.download)
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('PdfToDocxPage', () => {
  it('renders the heading and a disabled Convert button before a file is chosen', () => {
    render(<PdfToDocxPage />)
    expect(screen.getByRole('heading', { name: 'PDF to DOCX Converter' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Convert' })).toBeDisabled()
  })

  it('enables Convert and shows the file name after a PDF is chosen', async () => {
    const user = userEvent.setup()
    render(<PdfToDocxPage />)
    await user.upload(screen.getByLabelText(PICKER_LABEL), makeFile('syllabus.pdf'))
    expect(screen.getByText('syllabus.pdf')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Convert' })).toBeEnabled()
  })

  it('rejects a non-PDF file with an error and keeps Convert disabled', () => {
    render(<PdfToDocxPage />)
    fireEvent.change(screen.getByLabelText(PICKER_LABEL), {
      target: { files: [makeFile('notes.txt', 'hi', 'text/plain')] },
    })
    expect(screen.getByRole('alert')).toHaveTextContent('Only PDF files are accepted.')
    expect(screen.getByRole('button', { name: 'Convert' })).toBeDisabled()
  })

  it('rejects dropping more than one file at once', () => {
    render(<PdfToDocxPage />)
    fireEvent.drop(screen.getByText(PICKER_LABEL), {
      dataTransfer: { files: [makeFile('a.pdf'), makeFile('b.pdf')] },
    })
    expect(screen.getByRole('alert')).toHaveTextContent('Please upload only one PDF at a time.')
  })

  it('accepts a single dropped PDF', () => {
    render(<PdfToDocxPage />)
    fireEvent.drop(screen.getByText(PICKER_LABEL), { dataTransfer: { files: [makeFile('dropped.pdf')] } })
    expect(screen.getByText('dropped.pdf')).toBeInTheDocument()
  })

  it('posts the file as multipart form data to the convert endpoint', async () => {
    const fetchMock = vi.fn().mockResolvedValue(docxResponse('attachment; filename="report.docx"'))
    vi.stubGlobal('fetch', fetchMock)
    const user = userEvent.setup()
    render(<PdfToDocxPage />)
    const pdf = makeFile('report.pdf')

    await user.upload(screen.getByLabelText(PICKER_LABEL), pdf)
    await user.click(screen.getByRole('button', { name: 'Convert' }))

    await screen.findByText('Downloaded.')
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/pdf_to_docx/convert')
    expect(init.method).toBe('POST')
    expect(init.body).toBeInstanceOf(FormData)
    expect(init.body.get('file').name).toBe('report.pdf')
    expect(clickedDownloads).toEqual(['report.docx'])
  })

  it('saves a unicode file name sent in the filename* header form', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      docxResponse("attachment; filename*=utf-8''r%C3%A9sum%C3%A9%20%E6%97%A5%E6%9C%AC.docx"),
    ))
    const user = userEvent.setup()
    render(<PdfToDocxPage />)
    await user.upload(screen.getByLabelText(PICKER_LABEL), makeFile('résumé 日本.pdf'))
    await user.click(screen.getByRole('button', { name: 'Convert' }))

    await screen.findByText('Downloaded.')
    expect(clickedDownloads).toEqual(['résumé 日本.docx'])
  })

  it('disables the button and shows Converting… while the request is in flight', async () => {
    let resolve
    vi.stubGlobal('fetch', vi.fn(() => new Promise((r) => { resolve = r })))
    const user = userEvent.setup()
    render(<PdfToDocxPage />)
    await user.upload(screen.getByLabelText(PICKER_LABEL), makeFile('slow.pdf'))
    await user.click(screen.getByRole('button', { name: 'Convert' }))

    expect(screen.getByRole('button', { name: 'Converting…' })).toBeDisabled()
    resolve(docxResponse('attachment; filename="slow.docx"'))
    await screen.findByText('Downloaded.')
  })

  it('shows the server detail message when conversion fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      errorResponse(500, { detail: 'Could not convert this PDF.' }),
    ))
    const user = userEvent.setup()
    render(<PdfToDocxPage />)
    await user.upload(screen.getByLabelText(PICKER_LABEL), makeFile('bad.pdf'))
    await user.click(screen.getByRole('button', { name: 'Convert' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Could not convert this PDF.')
    expect(screen.queryByText('Downloaded.')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Convert' })).toBeEnabled()
  })

  it('joins a 422 validation detail array into readable text', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      errorResponse(422, { detail: [{ loc: ['body', 'file'], msg: 'Field required' }] }),
    ))
    const user = userEvent.setup()
    render(<PdfToDocxPage />)
    await user.upload(screen.getByLabelText(PICKER_LABEL), makeFile('x.pdf'))
    await user.click(screen.getByRole('button', { name: 'Convert' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Field required')
  })

  it('falls back to a status message when the error body is not JSON', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false, status: 502, json: async () => { throw new Error('not json') },
    }))
    const user = userEvent.setup()
    render(<PdfToDocxPage />)
    await user.upload(screen.getByLabelText(PICKER_LABEL), makeFile('x.pdf'))
    await user.click(screen.getByRole('button', { name: 'Convert' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Conversion failed (502).')
  })

  it('shows an error when the network request itself fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('Failed to fetch')))
    const user = userEvent.setup()
    render(<PdfToDocxPage />)
    await user.upload(screen.getByLabelText(PICKER_LABEL), makeFile('x.pdf'))
    await user.click(screen.getByRole('button', { name: 'Convert' }))

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Failed to fetch'))
  })
})

describe('filenameFromDisposition', () => {
  it('decodes the RFC 5987 filename* form', () => {
    expect(filenameFromDisposition("attachment; filename*=utf-8''%E6%97%A5%E6%9C%AC.docx", 'x.docx'))
      .toBe('日本.docx')
  })

  it('reads a quoted plain filename', () => {
    expect(filenameFromDisposition('attachment; filename="report.docx"', 'x.docx')).toBe('report.docx')
  })

  it('uses the fallback when the header is missing', () => {
    expect(filenameFromDisposition(null, 'fallback.docx')).toBe('fallback.docx')
  })

  it('falls back when filename* has malformed percent-encoding', () => {
    expect(filenameFromDisposition("attachment; filename*=utf-8''%E0%A4%A.docx", 'fallback.docx'))
      .toBe('fallback.docx')
  })
})

describe('errorMessage', () => {
  it('returns a string detail as-is', () => {
    expect(errorMessage({ detail: 'Only PDF files are accepted.' }, 400)).toBe('Only PDF files are accepted.')
  })

  it('joins the msg fields of a validation array', () => {
    expect(errorMessage({ detail: [{ msg: 'a' }, { msg: 'b' }] }, 422)).toBe('a; b')
  })

  it('falls back to the status code for an empty body', () => {
    expect(errorMessage({}, 500)).toBe('Conversion failed (500).')
  })
})
