# PDF to DOCX Converter

Turns one PDF into an editable Word (.docx) file. CETL staff use it when
an instructor sends a syllabus, handout or form only as a PDF and it needs
editing or remediation in Word. Run it whenever needed. It is the only
dashboard tool that never talks to Canvas. The upload is converted on the
server, sent back as a download, and deleted right away.

## Running it locally

1. Set up the dashboard once, as in the root `README.md` ("Setup"): the `.venv`,
   `npm install` in `frontend`, and a `.env` in the repo root.
2. In `.env`, this tool needs nothing: it doesn't use Canvas, so it works with no `.env` at all.
3. Start the backend and the frontend, each in its own PowerShell window at the repo root:

   ```powershell
   $env:PYTHONPATH = "shared"
   .\.venv\Scripts\python.exe -m uvicorn api.main:app --reload
   ```

   ```powershell
   cd frontend
   npm run dev
   ```

4. Open <http://localhost:5173/pdf_to_docx>.

**First run:** Convert any small PDF.

Without the frontend, the backend's own page <http://localhost:8000/docs> lists this
tool's endpoints under `pdf_to_docx` and can call them directly. A 503 error names a
setting missing from `.env`. The tests (see Testing below) need none of this setup
beyond the `.venv` and `npm install`.

## Using it

1. Open **PDF to DOCX** in the dashboard (`/pdf_to_docx`).
2. Drag one PDF onto the drop zone, or click it and pick a file. Only names
   ending in `.pdf` are accepted, one file at a time.
3. Click **Convert**. The button shows *Converting…* while the server works.
   When it finishes, the browser downloads `<original name>.docx` and the
   page says *Downloaded.*
4. If something goes wrong, a red message explains it, for example:
   - *The uploaded file is empty.*
   - *The uploaded file is not a valid PDF.* (for example, a Word file renamed to .pdf)
   - *Could not convert this PDF. It may be damaged, password-protected, or not a real PDF.*

The converter rebuilds text, tables and images as Word content. It does not
run OCR, so a scanned (image-only) PDF becomes a Word file of images.

## API

| Method | Path                        | Purpose |
|--------|-----------------------------|---------|
| POST   | `/api/pdf_to_docx/convert`  | Multipart upload with one `file` field. Returns the DOCX directly (`200`, `Content-Disposition: attachment`). |

Responses:

| Status | When |
|--------|------|
| 200 | Converted. Body is the DOCX. Non-ASCII names are sent as `filename*=utf-8''…` (RFC 5987). |
| 400 | The name doesn't end in `.pdf`, the file is empty, or there is no `%PDF-` header in its first 1 KB. |
| 422 | No `file` field in the request. |
| 500 | pdf2docx could not convert the file (generic message; the details go to the server log), or an unexpected error happened. |

## Configuration

The tool has no settings of its own and needs no Canvas credentials. It
uses one shared setting:

- `CETL_DATA_DIR`: when set, per-request working folders go under
  `<CETL_DATA_DIR>/tmp` (cleared at startup). When unset, the system temp
  folder is used. See `shared/elearning_shared/paths.py`.

## How it works

**This tool does not read from or write to Canvas.**

1. `routes.convert_pdf` checks the upload's name ends in `.pdf`. It ignores
   the browser's content type, which is often `application/octet-stream`.
2. It creates a private working folder (`tempfile.mkdtemp`, prefix
   `pdf_to_docx_`). Each request gets its own, so two uploads with the
   same name can't collide.
3. It writes the upload to `input.pdf` in 1 MB chunks, then rejects empty
   files and files with no `%PDF-` header.
4. `service.convert` runs pdf2docx in a worker thread
   (`asyncio.to_thread`), so a long conversion doesn't stall the rest of
   the dashboard. Any pdf2docx failure, whether it happens opening the file
   or converting it, becomes a `ConversionError`.
5. On success it streams `output.docx` back as `<original stem>.docx`.
   Any folder path the browser sent with the name is removed. A
   background task deletes the working folder after the response is sent.
   On any failure the folder is deleted before the error goes out.

## Files

- `__init__.py`: package marker and a short history of the port.
- `routes.py`: the `/convert` endpoint, upload checks, temp-folder lifecycle, and download name.
- `service.py`: `convert()`, a thin wrapper around `pdf2docx.Converter` that turns failures into `ConversionError`.
- `exceptions.py`: `ConversionError`.
- `metadata.py`: dashboard metadata (name, description, outputs).
- `tests/test_service.py`: unit tests, including real conversions of small PDFs generated with PyMuPDF.
- `../../tests/api/test_pdf_to_docx_routes.py`: route contract tests (validation, filenames, errors, cleanup).
- `../../frontend/src/tools/pdf_to_docx/PdfToDocxPage.jsx` (+ `.test.jsx`): the dashboard page.

## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest tools/pdf_to_docx tests/api/test_pdf_to_docx_routes.py -m "not integration" -q -p no:cacheprovider
cd frontend; npx vitest run src/tools/pdf_to_docx
```

All tests run offline. The service tests create their own PDFs.

## Known limitations / TODO

- **No upload size limit.** The upload is streamed to disk, not held in
  memory. Even so, a very large or many-hundred-page PDF ties up a worker
  thread until pdf2docx finishes, and the browser just waits. A size cap,
  or a move to the job/SSE pattern with progress, would help if that
  becomes a problem.
- Password-protected PDFs aren't supported (there is no password field).
  They fail with the generic conversion message.
- No OCR for scanned PDFs.
- The conversion can't be cancelled. If the browser disconnects while
  pdf2docx is running, the worker thread still runs to completion.
- Layout fidelity is whatever pdf2docx produces. Complex multi-column or
  form-heavy PDFs may need cleanup in Word.
