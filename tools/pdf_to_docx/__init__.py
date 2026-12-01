"""pdf_to_docx — converts an uploaded PDF to DOCX via pdf2docx.

The one tool in the migration with no Canvas involvement at all: a
single synchronous upload -> convert -> download request, no job
registry, no SSE. Ported from the standalone `pdf-to-docx` reference
project, whose own two documented fixes (see docs/HISTORY.md) are
preserved here: unique on-disk names for both the input and output
temp files (so two concurrent uploads of a same-named PDF can't
collide), and wrapping Converter() construction itself (not just
.convert()) in the try/except that raises ConversionError.
"""
