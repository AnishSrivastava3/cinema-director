#!/opt/homebrew/bin/python3
"""
Text extractor: reads any supported script file format and returns plain text.
Supported: .txt, .fountain, .pdf, .docx
"""

from pathlib import Path


def extract_text(file_path: str) -> str:
    """
    Extract plain text from a script file.

    Supports: .txt, .fountain, .pdf, .docx
    Falls back to UTF-8 text read for unrecognised extensions.

    Args:
        file_path: Absolute or relative path to the script file.

    Returns:
        Plain text content as a string.

    Raises:
        FileNotFoundError: If the file does not exist.
        RuntimeError: If extraction fails.
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Script file not found: {file_path}")

    suffix = path.suffix.lower()

    if suffix == ".pdf":
        return _extract_pdf(path)
    elif suffix == ".docx":
        return _extract_docx(path)
    elif suffix in (".txt", ".fountain", ".fdx", ""):
        return _extract_text(path)
    else:
        # Unknown extension — try plain text
        return _extract_text(path)


def _extract_pdf(path: Path) -> str:
    try:
        import pdfplumber
    except ImportError:
        raise RuntimeError(
            "pdfplumber is required for PDF support. Run: pip install pdfplumber"
        )

    text_parts: list[str] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text()
            if page_text:
                text_parts.append(page_text)

    if not text_parts:
        raise RuntimeError(f"No text could be extracted from PDF: {path}")

    return "\n\n".join(text_parts)


def _extract_docx(path: Path) -> str:
    try:
        import docx
    except ImportError:
        raise RuntimeError(
            "python-docx is required for DOCX support. Run: pip install python-docx"
        )

    doc = docx.Document(str(path))
    paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]

    if not paragraphs:
        raise RuntimeError(f"No text could be extracted from DOCX: {path}")

    return "\n\n".join(paragraphs)


def _extract_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="latin-1")
