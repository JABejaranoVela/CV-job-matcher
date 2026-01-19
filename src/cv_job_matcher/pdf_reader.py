from __future__ import annotations
import re
import pymupdf


def _normalize_text(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_text_from_pdf_bytes(pdf_bytes: bytes, *, sort: bool = True) -> str:
    """
    Extrae texto plano de un PDF en memoria.
    sort=True puede ayudar a un orden de lectura más natural en algunos PDFs.
    """
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    parts: list[str] = []
    for page in doc:
        parts.append(page.get_text("text", sort=sort))
    return _normalize_text("\n".join(parts))
