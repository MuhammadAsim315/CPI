"""Section-aware chunking (FR-09: "section-aware chunks of about 400 tokens").

Algorithm
---------
1. **Heading detection** - a text block is a heading when it is short, does not
   end like a sentence, and is visually or structurally marked: larger font than
   the body text, bold, ALL CAPS, or numbered ("1.2", "Section 3", "Article IV").
2. **Heading hierarchy** - levels come from the numbering depth ("2.3.1" -> 3)
   or from the font-size rank; a stack produces a heading path such as
   ``Leave Policy > Annual Leave > Carry Forward``.
3. **Sections** - body text is grouped under its heading path. Very small
   sections (< ``min_tokens``) are merged with their heading kept inline, so no
   chunk is a useless two-word fragment: BACKWARD into the previous section when
   both share the same top-level heading (a sub-section stays with its parent),
   otherwise forward into the next section.
4. **Packing** - inside a section, paragraphs are packed greedily up to
   ``target_tokens``. Oversized paragraphs are split at sentence boundaries and
   oversized sentences at word boundaries. Consecutive chunks of one section
   share up to ``overlap_tokens`` of trailing sentences so a rule that straddles
   a boundary is still retrievable. **Chunks never cross section boundaries.**

Why ~400 tokens: bge-small / MiniLM have a 512-token input limit; 400 tokens of
body + the heading prefix stays below it (no silent truncation), while being
large enough to hold a complete policy clause.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from app.ingestion.pdf_parser import TextBlock

TokenCounter = Callable[[str], int]

_WORDPIECE_RE = re.compile(r"\w+|[^\w\s]")
_NUMBERED_HEADING = re.compile(
    r"^(?P<num>(?:\d+\.)*\d+\.?|[IVXLC]+\.|[A-Z]\.|"
    r"(?:section|article|chapter|part|clause|annex|annexure|appendix|schedule)\s+[\w.]+)"
    r"[:.)]?\s+(?P<title>\S.*)$",
    re.IGNORECASE,
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+(?=[\"'(\[]?[A-Z0-9•])")
_MINOR_WORDS = {"a", "an", "the", "and", "or", "of", "for", "to", "in", "on", "at", "by", "with", "&"}
_MAX_HEADING_CHARS = 120
_MAX_HEADING_WORDS = 15


def approx_token_count(text: str) -> int:
    """Fast approximation of BERT WordPiece token count (~1.2 tokens per word/punct)."""
    return math.ceil(len(_WORDPIECE_RE.findall(text)) * 1.2)


@dataclass(slots=True)
class ChunkDraft:
    index: int
    text: str
    heading_path: list[str]
    page_start: int
    page_end: int
    token_count: int

    @property
    def heading(self) -> str:
        return " > ".join(self.heading_path)


@dataclass(slots=True)
class _Section:
    path: list[str]
    paras: list[tuple[str, int]] = field(default_factory=list)  # (text, page)


@dataclass(slots=True)
class _Unit:
    text: str
    page: int
    tokens: int
    para_id: int


# ------------------------------------------------------------------ headings
def _numbering_depth(num: str) -> int | None:
    num = num.strip().rstrip(".")
    if re.fullmatch(r"(?:\d+\.)*\d+", num):
        return min(num.count(".") + 1, 6)
    if re.match(r"(?i)(section|article|chapter|part|annex|annexure|appendix|schedule)\b", num):
        return 1
    return None  # roman numerals / letters: decided by style


def _looks_like_heading(block: TextBlock, body_size: float) -> bool:
    text = block.text.strip()
    if not text or "\n" in text or len(text) > _MAX_HEADING_CHARS:
        return False
    words = text.split()
    if len(words) > _MAX_HEADING_WORDS:
        return False
    if text.endswith((".", ";", ",")) and not _NUMBERED_HEADING.match(text.rstrip(".")):
        return False
    if text.endswith((".", ";", ",")) and len(words) > 6:
        return False
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return False
    larger = block.font_size >= body_size * 1.15
    caps = len(letters) >= 4 and all(c.isupper() for c in letters)
    numbered = bool(_NUMBERED_HEADING.match(text)) and len(words) <= 10
    if larger or caps:
        return True
    if block.bold and len(words) <= 12:
        return True
    # Numbered, title-cased line in body font (e.g. "3.2 Carry Forward"), but not a
    # numbered body sentence such as "2. Leave must be approved by the manager".
    if not numbered or text.endswith("."):
        return False
    title_words = [w for w in _NUMBERED_HEADING.match(text).group("title").split() if w[:1].isalpha()]  # type: ignore[union-attr]
    significant = [w for w in title_words if w.lower() not in _MINOR_WORDS]
    return bool(significant) and sum(w[0].isupper() for w in significant) / len(significant) >= 0.6


def _heading_levels(blocks: list[TextBlock], body_size: float) -> dict[int, int]:
    """Map block index -> heading level for every block detected as a heading."""
    candidates = [i for i, b in enumerate(blocks) if _looks_like_heading(b, body_size)]
    larger_sizes = sorted({blocks[i].font_size for i in candidates if blocks[i].font_size >= body_size * 1.15}, reverse=True)
    size_rank = {size: rank + 1 for rank, size in enumerate(larger_sizes)}
    deepest_style_level = len(size_rank) + 1
    levels: dict[int, int] = {}
    for i in candidates:
        b = blocks[i]
        m = _NUMBERED_HEADING.match(b.text.strip())
        depth = _numbering_depth(m.group("num")) if m else None
        if depth is not None:
            levels[i] = depth
        elif b.font_size in size_rank:
            levels[i] = size_rank[b.font_size]
        else:
            levels[i] = deepest_style_level
    return levels


def _build_sections(blocks: list[TextBlock], body_size: float) -> list[_Section]:
    levels = _heading_levels(blocks, body_size)
    stack: list[tuple[int, str]] = []
    sections: list[_Section] = [_Section(path=[])]  # preamble before the first heading
    for i, block in enumerate(blocks):
        if i in levels:
            level = levels[i]
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, block.text.strip().rstrip(":")))
            sections.append(_Section(path=[title for _, title in stack]))
        else:
            sections[-1].paras.append((block.text, block.page))
    return [s for s in sections if s.paras]


# ------------------------------------------------------------------ splitting
def _split_sentences(text: str) -> list[str]:
    out: list[str] = []
    for line in text.split("\n"):
        out.extend(s.strip() for s in _SENTENCE_SPLIT.split(line) if s.strip())
    return out


def _hard_split(text: str, target: int, count: TokenCounter) -> list[str]:
    words = text.split()
    step = max(1, int(target / 1.3))
    pieces: list[str] = []
    i = 0
    while i < len(words):
        n = step
        piece = " ".join(words[i : i + n])
        while n > 1 and count(piece) > target:  # tighten if the approximation was optimistic
            n = int(n * 0.8)
            piece = " ".join(words[i : i + n])
        pieces.append(piece)
        i += n
    return pieces


class SectionAwareChunker:
    def __init__(
        self,
        target_tokens: int = 400,
        overlap_tokens: int = 50,
        min_tokens: int = 40,
        token_counter: TokenCounter = approx_token_count,
    ) -> None:
        if overlap_tokens >= target_tokens:
            raise ValueError("overlap_tokens must be smaller than target_tokens")
        self.target = target_tokens
        self.overlap = overlap_tokens
        self.min_tokens = min_tokens
        self.count = token_counter

    # ---------------------------------------------------------------- public
    def chunk(self, blocks: list[TextBlock], body_font_size: float) -> list[ChunkDraft]:
        sections = self._merge_small_sections(_build_sections(blocks, body_font_size))
        drafts: list[ChunkDraft] = []
        for section in sections:
            for units in self._pack(self._units(section)):
                text = self._join(units)
                drafts.append(
                    ChunkDraft(
                        index=len(drafts),
                        text=text,
                        heading_path=list(section.path),
                        page_start=min(u.page for u in units),
                        page_end=max(u.page for u in units),
                        token_count=self.count(text),
                    )
                )
        return drafts

    # --------------------------------------------------------------- helpers
    def _section_tokens(self, s: _Section) -> int:
        return sum(self.count(t) for t, _ in s.paras)

    def _merge_small_sections(self, sections: list[_Section]) -> list[_Section]:
        merged: list[_Section] = []
        carry: list[tuple[str, int]] = []
        for idx, sec in enumerate(sections):
            paras = carry + sec.paras
            carry = []
            is_last = idx == len(sections) - 1
            tokens = sum(self.count(t) for t, _ in paras)
            if tokens < self.min_tokens:
                heading = sec.path[-1] if sec.path else ""
                inline = ([(heading + ":", paras[0][1])] if heading else []) + paras
                prev = merged[-1] if merged else None
                # Prefer merging BACKWARD into the previous section when both live under the same
                # top-level heading (e.g. "2.1 Carry Forward" belongs with "2. Annual Leave",
                # not with the following "3. Sick Leave"), as long as it still fits.
                if (
                    prev is not None
                    and sec.path
                    and prev.path[:1] == sec.path[:1]
                    and self._section_tokens(prev) + tokens <= self.target
                ):
                    prev.paras.extend(inline)
                    continue
                nxt = sections[idx + 1] if not is_last else None
                same_topic = nxt is not None and nxt.path[:1] == sec.path[:1]
                # FORWARD merge into the next section only for real fragments (e.g. "Scope: All
                # staff.") or within the same topic; a short but complete clause under its own
                # top-level heading (e.g. "3. Sick Leave") stays a chunk of its own.
                if nxt is not None and (same_topic or tokens < self.min_tokens // 2):
                    carry = inline
                    continue
            merged.append(_Section(path=sec.path, paras=paras))
        if carry:  # trailing tiny section -> append to previous one if possible
            if merged:
                merged[-1].paras.extend(carry)
            else:
                merged.append(_Section(path=[], paras=carry))
        return merged

    def _units(self, section: _Section) -> list[_Unit]:
        units: list[_Unit] = []
        for para_id, (text, page) in enumerate(section.paras):
            tokens = self.count(text)
            if tokens <= self.target:
                units.append(_Unit(text, page, tokens, para_id))
                continue
            for sentence in _split_sentences(text):
                st = self.count(sentence)
                if st <= self.target:
                    units.append(_Unit(sentence, page, st, para_id))
                else:
                    for piece in _hard_split(sentence, self.target, self.count):
                        units.append(_Unit(piece, page, self.count(piece), para_id))
        return units

    def _pack(self, units: list[_Unit]) -> list[list[_Unit]]:
        groups: list[list[_Unit]] = []
        cur: list[_Unit] = []
        cur_tokens = 0
        for unit in units:
            if cur and cur_tokens + unit.tokens > self.target:
                groups.append(cur)
                overlap: list[_Unit] = []
                ov_tokens = 0
                for prev in reversed(cur):
                    if ov_tokens + prev.tokens > self.overlap:
                        break
                    overlap.insert(0, prev)
                    ov_tokens += prev.tokens
                if ov_tokens + unit.tokens > self.target:
                    overlap, ov_tokens = [], 0
                cur, cur_tokens = overlap, ov_tokens
            cur.append(unit)
            cur_tokens += unit.tokens
        if cur:
            groups.append(cur)
        return groups

    @staticmethod
    def _join(units: list[_Unit]) -> str:
        out = units[0].text
        for prev, unit in zip(units, units[1:], strict=False):
            out += (" " if unit.para_id == prev.para_id else "\n\n") + unit.text
        return out
