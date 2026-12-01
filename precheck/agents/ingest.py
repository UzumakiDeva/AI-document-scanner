"""Ingest agent: PDF -> per-page text/scan flag, page-gap detection. No LLM, zero cost.

Cost design: only text is extracted eagerly. Page images for scans are rendered lazily
(`render_page_png`) at low DPI grayscale so downstream vision calls stay cheap.
Filenames are never trusted for classification; they are only identifiers.
"""
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf as fitz

MIN_TEXT_WORDS = 15  # below this a page with an image is treated as a scan
_MARKER = re.compile(r"\bPage\s+(\d+)\s+of\s+(\d+)\b", re.I)


@dataclass
class IngestedPage:
    number: int  # 1-based physical page
    text: str
    is_scan: bool  # image-only page: needs vision/OCR
    marker: tuple[int, int] | None = None  # (page, of) printed on the page


@dataclass
class IngestedDoc:
    file: str
    sha256: str
    pages: list[IngestedPage] = field(default_factory=list)
    readable: bool = True  # False if the PDF could not be opened
    pages_missing: bool = False  # numbering shows a gap
    gap_reason: str | None = None

    @property
    def is_scan(self) -> bool:
        return bool(self.pages) and all(p.is_scan for p in self.pages)

    @property
    def text(self) -> str:
        return "\n".join(p.text for p in self.pages)


def detect_gap(markers: list[tuple[int, int] | None], n_pages: int) -> tuple[bool, str | None]:
    """Gap if the printed 'Page X of Y' markers disagree with the physical pages.

    Pages without a marker (scans, payslips) give no evidence, so they never create a gap.
    """
    found = [m for m in markers if m]
    if not found:
        return False, None
    totals = {y for _, y in found}
    if len(totals) > 1:
        return True, f"inconsistent page totals {sorted(totals)}"
    total = totals.pop()
    nums = sorted({x for x, _ in found})
    missing = [i for i in range(1, total + 1) if i not in nums]
    if n_pages < total or missing:
        return True, f"expected {total} pages, pages {missing or list(range(n_pages + 1, total + 1))} absent"
    return False, None


def ingest_file(path: str | Path) -> IngestedDoc:
    path = Path(path)
    data = path.read_bytes()
    doc = IngestedDoc(file=path.name, sha256=hashlib.sha256(data).hexdigest())
    try:
        pdf = fitz.open(stream=data, filetype="pdf")
    except Exception:
        doc.readable = False
        return doc
    if pdf.needs_pass or pdf.page_count == 0:  # encrypted or empty: cannot be reviewed
        doc.readable = False
        return doc
    for i, page in enumerate(pdf, start=1):
        text = page.get_text("text").strip()
        words = len(text.split())
        m = _MARKER.search(text)
        marker = (int(m.group(1)), int(m.group(2))) if m else None
        is_scan = words < MIN_TEXT_WORDS and bool(page.get_images(full=True))
        doc.pages.append(IngestedPage(i, text, is_scan, marker))
    doc.pages_missing, doc.gap_reason = detect_gap([p.marker for p in doc.pages], len(doc.pages))
    return doc


def ingest_pack(folder: str | Path) -> list[IngestedDoc]:
    """Ingest every PDF in a pack folder, sorted by file name (stable output)."""
    return [ingest_file(p) for p in sorted(Path(folder).glob("*.pdf"), key=lambda p: p.name.lower())]


def render_page_png(path: str | Path, page_number: int, dpi: int = 150) -> bytes:
    """Render one page as grayscale PNG for a vision call (lazy, cost-controlled)."""
    pdf = fitz.open(str(path))
    pix = pdf[page_number - 1].get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
    return pix.tobytes("png")


def run(folder: str | Path) -> list[IngestedDoc]:
    return ingest_pack(folder)
