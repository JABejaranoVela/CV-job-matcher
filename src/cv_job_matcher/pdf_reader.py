from __future__ import annotations
import re
import pymupdf


def _normalize_text(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_pages_from_pdf_bytes(pdf_bytes: bytes, *, sort: bool = True) -> list[str]:
    """
    Devuelve una lista con el texto de cada página (ya normalizado).
    Esto permite devolver evidencia con nº de página.
    """
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    pages: list[str] = []
    for page in doc:
        page_text = page.get_text("text", sort=sort)
        pages.append(_normalize_text(page_text))
    return pages


def extract_text_from_pdf_bytes(pdf_bytes: bytes, *, sort: bool = True) -> str:
    """
    Devuelve el texto completo del PDF (concatenando páginas).
    """
    pages = extract_pages_from_pdf_bytes(pdf_bytes, sort=sort)
    return _normalize_text("\n\n".join(pages))
