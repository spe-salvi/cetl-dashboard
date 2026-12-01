"""exceptions.py — custom exceptions for pdf_to_docx."""

from elearning_shared.exceptions import ElearningError


class ConversionError(ElearningError):
    """Raised when pdf2docx fails to convert a file — whether that happens
    opening/constructing the Converter or during the actual .convert() call."""
