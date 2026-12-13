"""PDF parsing (FR-07) with layout signals for section-aware chunking.

PyMuPDF is used because, unlike plain text extractors, it exposes per-span
font size and weight. Those signals let the chunker recognise headings and
keep chunks inside section boundaries (FR-09).

Cleaning steps:
* Unicode NFKC normalisation (ligatures such as "ﬁ" -> "fi"), zero-width chars removed.
* Repeated running headers / footers and page numbers are removed - they
  would otherwise pollute every chunk and every embedding.
* Hyphenated line breaks ("employ-\\nee") are re-joined.
* Scanned PDFs (no text layer) are detected and rejected with a clear message.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

import pymupdf

from app.core.errors import InvalidDocumentError

_BOLD_FLAG = 1 << 4
_ZERO_WIDTH = re.compile(r"[​-‏  ﻿­]")
_WS = re.compile(r"[ \t ]+")
_PAGE_NUMBER = re.compile(r"^(page\s*)?\d{1,4}(\s*(of|/)\s*\d{1,4})?$", re.IGNORECASE)
# Footer lines such as "Confidential - do not distribute   Page 3 of 9" (works even for 1-page docs).
_PAGE_LABEL = re.compile(r"\bpage\s*\d{1,4}(\s*(of|/)\s*\d{1,4})?\s*$", re.IGNORECASE)
_BULLET_START = re.compile(r"^(•|●|▪|-|\*|\(?[a-z0-9]{1,3}[.)])\s+", re.IGNORECASE)
_MARGIN_FRACTION = 0.08  # top/bottom 8% of the page is considered header/footer zone


@dataclass(slots=True)
class TextBlock:
    text: str
    page: int  # 1-based
    font_size: float
    bold: bool


@dataclass(slots=True)
class ParsedDocument:
    page_count: int
    blocks: list[TextBlock]
    body_font_size: float
    stats: dict[str, int] = field(default_factory=dict)

    @property
    def char_count(self) -> int:
        return sum(len(b.text) for b in self.blocks)


@dataclass(slots=True)
class _Line:
    text: str
    size: float
    bold: bool
    page: int
    block_no: int
    in_margin: bool


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = _ZERO_WIDTH.sub("", text)
    return _WS.sub(" ", text).strip()


def _signature(text: str) -> str:
    """Header/footer fingerprint: digits masked so 'Page 3' == 'Page 4'."""
    return re.sub(r"\d+", "#", text.lower()).strip()


def _extract_lines(doc: pymupdf.Document) -> list[_Line]:
    lines: list[_Line] = []
    for page_index, page in enumerate(doc):
        height = page.rect.height or 1.0
        data = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT, sort=True)
        for block_no, block in enumerate(data.get("blocks", [])):
            if block.get("type") != 0:  # 0 = text, 1 = image
                continue
            for line in block.get("lines", []):
                spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
                if not spans:
                    continue
                text = normalize_text("".join(s["text"] for s in line["spans"]))
                if not text:
                    continue
                # Dominant style by character count
                chars = sum(len(s["text"]) for s in spans) or 1
                bold_chars = sum(
                    len(s["text"]) for s in spans if (s.get("flags", 0) & _BOLD_FLAG) or "bold" in s.get("font", "").lower()
                )
                size_counter: Counter[float] = Counter()
                for s in spans:
                    size_counter[round(float(s.get("size", 0.0)) * 2) / 2] += len(s["text"])
                y0, y1 = line["bbox"][1], line["bbox"][3]
                lines.append(
                    _Line(
                        text=text,
                        size=size_counter.most_common(1)[0][0],
                        bold=bold_chars / chars > 0.6,
                        page=page_index + 1,
                        block_no=block_no,
                        in_margin=y1 < height * _MARGIN_FRACTION or y0 > height * (1 - _MARGIN_FRACTION),
                    )
                )
    return lines


def _body_size(lines: list[_Line]) -> float:
    """Dominant font size of the main text area (margins excluded: in short documents the
    header/footer small print can outweigh the body text)."""
    weights: Counter[float] = Counter()
    for ln in lines:
        if not ln.in_margin:
            weights[ln.size] += len(ln.text)
    return weights.most_common(1)[0][0] if weights else 11.0


def _remove_running_headers(lines: list[_Line], page_count: int) -> tuple[list[_Line], int]:
    body = _body_size(lines)
    pages_per_sig: dict[str, set[int]] = {}
    for ln in lines:
        if ln.in_margin:
            pages_per_sig.setdefault(_signature(ln.text), set()).add(ln.page)
    threshold = max(2, int(page_count * 0.5))
    repeated = {sig for sig, pages in pages_per_sig.items() if len(pages) >= threshold}
    kept: list[_Line] = []
    removed = 0
    for ln in lines:
        if ln.in_margin and (
            _signature(ln.text) in repeated
            or _PAGE_NUMBER.match(ln.text)
            or _PAGE_LABEL.search(ln.text)
            # small print in the margin = running header/footer, even on 1-page documents
            or ln.size < body * 0.85
        ):
            removed += 1
            continue
        kept.append(ln)
    return kept, removed


def _join_lines(parts: list[str]) -> str:
    out = ""
    for part in parts:
        if not out:
            out = part
        elif out.endswith("-") and part[:1].islower():
            out = out[:-1] + part  # de-hyphenate
        elif _BULLET_START.match(part):
            out += "\n" + part
        else:
            out += " " + part
    return out


def _group_into_blocks(lines: list[_Line]) -> list[TextBlock]:
    """Consecutive lines of the same PDF block and same style form one paragraph.
    A style change (e.g. bold heading line followed by body text) starts a new one."""
    blocks: list[TextBlock] = []
    cur: list[_Line] = []

    def flush() -> None:
        if cur:
            blocks.append(
                TextBlock(text=_join_lines([c.text for c in cur]), page=cur[0].page, font_size=cur[0].size, bold=cur[0].bold)
            )
            cur.clear()

    for ln in lines:
        if cur:
            prev = cur[-1]
            same_block = prev.page == ln.page and prev.block_no == ln.block_no
            same_style = abs(prev.size - ln.size) < 0.6 and prev.bold == ln.bold
            if not (same_block and same_style):
                flush()
        cur.append(ln)
    flush()
    return blocks


def parse_pdf(data: bytes, *, max_chars: int) -> ParsedDocument:
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise InvalidDocumentError("PDF is corrupt or unreadable", code="corrupt_pdf") from exc
    try:
        page_count = doc.page_count
        lines = _extract_lines(doc)
    finally:
        doc.close()

    total_chars = sum(len(ln.text) for ln in lines)
    if total_chars > max_chars:
        raise InvalidDocumentError(
            f"Document text exceeds the {max_chars:,} character limit", code="text_too_large"
        )
    # Fewer than ~10 characters per page means there is no real text layer.
    if total_chars < max(20, 10 * page_count):
        raise InvalidDocumentError(
            "No extractable text found. The PDF appears to be scanned images; OCR is not enabled.",
            code="scanned_pdf",
        )

    lines, removed = _remove_running_headers(lines, page_count)
    blocks = _group_into_blocks(lines)

    size_weights: Counter[float] = Counter()
    for b in blocks:
        size_weights[b.font_size] += len(b.text)
    body = size_weights.most_common(1)[0][0] if size_weights else 11.0

    return ParsedDocument(
        page_count=page_count,
        blocks=blocks,
        body_font_size=body,
        stats={"lines": len(lines), "header_footer_lines_removed": removed, "blocks": len(blocks)},
    )
