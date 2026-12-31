"""Resume handling: validate, extract text in memory, remove personal details. Files never touch disk.

Requests to the Alumnx Gemini key are logged by the organisers, so the name, email, phone and profile
links are removed before any model sees the text.
"""
import io
import re

from . import config

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{8,}\d)(?!\w)")
URL = re.compile(r"(?:https?://|www\.)\S+|\b(?:linkedin|github)\.com/\S+", re.I)


class BadUpload(ValueError):
    pass


def detect_type(filename: str, data: bytes) -> str:
    """Trust magic bytes, not the extension."""
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:4] == b"PK\x03\x04" and filename.lower().endswith(".docx"):
        return "docx"
    raise BadUpload("Please upload a PDF or Word (.docx) resume.")


def extract_text(filename: str, data: bytes) -> str:
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise BadUpload(f"File is too large (max {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB).")
    kind = detect_type(filename, data)
    try:
        if kind == "pdf":
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise BadUpload("This PDF is password protected.")
            text = "\n".join((p.extract_text() or "") for p in reader.pages[:6])
        else:
            import docx
            d = docx.Document(io.BytesIO(data))
            parts = [p.text for p in d.paragraphs]
            for t in d.tables:
                for row in t.rows:
                    parts.append(" ".join(c.text for c in row.cells))
            text = "\n".join(parts)
    except BadUpload:
        raise
    except Exception:
        raise BadUpload("I couldn't read that file. Is it a valid PDF or .docx?")
    text = re.sub(r"[ \t]+", " ", text).strip()
    if len(text) < 80:
        raise BadUpload("I couldn't find readable text (scanned image PDFs aren't supported yet).")
    return text


def _likely_name(text: str) -> str | None:
    """Resumes open with the candidate's name, alone or before separators ("Jane Doe | Engineer")."""
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        first = re.split(r"\s*[|,•·–—]\s*|\s{3,}", s)[0].strip()
        if 2 <= len(first.split()) <= 4 and re.fullmatch(r"[A-Za-z][A-Za-z .'-]*", first):
            return first
        return None  # first non-empty line doesn't start with a name: don't guess
    return None


def scrub(text: str) -> str:
    """Remove name, email, phone numbers and profile links before any model, tool or database sees it."""
    name = _likely_name(text)
    if name:
        text = re.sub(re.escape(name), "[name]", text, flags=re.I)
        for part in name.replace(".", " ").split():  # stray first/last names elsewhere
            if len(part) >= 3:
                text = re.sub(rf"\b{re.escape(part)}\b", "[name]", text, flags=re.I)
    text = EMAIL.sub("[email]", text)
    text = URL.sub("[link]", text)
    text = PHONE.sub("[phone]", text)
    return text[:12000]
