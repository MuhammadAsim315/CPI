"""PDF parsing (FR-07) and section-aware chunking (FR-09)."""

from __future__ import annotations

import pytest

from app.core.errors import InvalidDocumentError
from app.ingestion.chunking import SectionAwareChunker, approx_token_count
from app.ingestion.pdf_parser import TextBlock, parse_pdf
from tests.pdf_factory import Section, build_pdf, build_scanned_pdf, leave_policy_sections


def test_parser_extracts_text_and_removes_running_header_footer() -> None:
    parsed = parse_pdf(build_pdf(leave_policy_sections() * 3), max_chars=1_000_000)
    assert parsed.page_count >= 2
    text = "\n".join(b.text for b in parsed.blocks)
    assert "20 working days of paid annual leave" in text
    # Running header & "Page N of M" footer appear on every page and must be stripped.
    assert "ACME Corporation - Internal Policy" not in text
    assert "Page 1 of" not in text
    assert parsed.stats["header_footer_lines_removed"] >= 2 * parsed.page_count
    assert parsed.body_font_size == pytest.approx(10.5, abs=0.5)


def test_parser_detects_bold_large_headings() -> None:
    parsed = parse_pdf(build_pdf(leave_policy_sections()), max_chars=1_000_000)
    headings = [b for b in parsed.blocks if b.bold and b.font_size > parsed.body_font_size]
    assert [h.text for h in headings][:2] == ["1. Purpose", "2. Annual Leave"]


def test_scanned_pdf_is_rejected_with_clear_message() -> None:
    with pytest.raises(InvalidDocumentError) as exc:
        parse_pdf(build_scanned_pdf(), max_chars=1_000_000)
    assert exc.value.code == "scanned_pdf"


def test_text_limit_enforced() -> None:
    with pytest.raises(InvalidDocumentError) as exc:
        parse_pdf(build_pdf(leave_policy_sections()), max_chars=100)
    assert exc.value.code == "text_too_large"


# ------------------------------------------------------------------ chunking
def _chunks(sections: list[Section], **kw):  # type: ignore[no-untyped-def]
    parsed = parse_pdf(build_pdf(sections), max_chars=1_000_000)
    return SectionAwareChunker(**{"target_tokens": 120, "overlap_tokens": 20, "min_tokens": 10, **kw}).chunk(
        parsed.blocks, parsed.body_font_size
    )


def test_heading_paths_are_hierarchical() -> None:
    chunks = _chunks(leave_policy_sections())
    paths = [c.heading for c in chunks]
    assert "2. Annual Leave" in paths
    assert "2. Annual Leave > 2.1 Carry Forward" in paths  # level-2 heading nested under level 1
    assert "3. Sick Leave" in paths  # level-1 heading pops the stack


def test_chunks_never_cross_section_boundaries() -> None:
    chunks = _chunks(leave_policy_sections())
    for c in chunks:
        if c.heading.endswith("Sick Leave"):
            assert "annual leave" not in c.text.lower() or "carried forward" in c.text.lower()
            assert "Carry Forward" not in c.text
    carry = [c for c in chunks if c.heading.endswith("Carry Forward")]
    assert carry and all("31 March" in c.text for c in carry)


def test_chunk_size_limit_and_overlap_on_long_section() -> None:
    sentences = [f"Rule {i}: employees in grade {i} must submit claim form HR-{i} within {i} days." for i in range(60)]
    # each sentence is ~24 tokens, so an overlap budget of 40 carries exactly one sentence
    chunks = _chunks([Section("Expense Claims", [" ".join(sentences)])], overlap_tokens=40)
    assert len(chunks) >= 4
    assert all(c.token_count <= 120 for c in chunks)
    # Consecutive chunks of one section share trailing sentences (overlap).
    first_tail = chunks[0].text.split(". ")[-1]
    assert first_tail.rstrip(".") in chunks[1].text
    # Every rule survives chunking.
    joined = " ".join(c.text for c in chunks)
    assert all(f"HR-{i} " in joined for i in range(60))


def test_tiny_section_merged_into_next_with_inline_heading() -> None:
    sections = [Section("Scope", ["All staff."]), Section("Overtime", ["Overtime is paid at 1.5 times the hourly rate " * 3])]
    parsed = parse_pdf(build_pdf(sections, running_header=None), max_chars=1_000_000)
    chunks = SectionAwareChunker(target_tokens=120, overlap_tokens=20, min_tokens=10).chunk(
        parsed.blocks, parsed.body_font_size
    )
    assert len(chunks) == 1
    assert chunks[0].text.startswith("Scope:")
    assert chunks[0].heading == "Overtime"


def test_single_page_footer_with_page_label_removed() -> None:
    parsed = parse_pdf(build_pdf([Section("Overtime", ["Overtime is paid at 1.5 times the rate."])]), max_chars=10_000)
    text = " ".join(b.text for b in parsed.blocks)
    assert "Page 1 of 1" not in text and "Overtime is paid" in text


def test_numbered_body_sentence_is_not_a_heading() -> None:
    blocks = [
        TextBlock("Leave Rules", 1, 16, True),
        TextBlock("2. Leave must be approved by the line manager", 1, 10.5, False),
        TextBlock("Body text that explains the leave approval process in some detail for everyone.", 1, 10.5, False),
    ]
    chunks = SectionAwareChunker(target_tokens=200, overlap_tokens=20, min_tokens=1).chunk(blocks, 10.5)
    assert len(chunks) == 1
    assert chunks[0].heading == "Leave Rules"
    assert "approved by the line manager" in chunks[0].text


def test_page_ranges_tracked() -> None:
    chunks = _chunks(leave_policy_sections() * 3)
    assert chunks[0].page_start == 1
    assert max(c.page_end for c in chunks) >= 2
    assert all(c.page_start <= c.page_end for c in chunks)


def test_overlap_must_be_smaller_than_target() -> None:
    with pytest.raises(ValueError):
        SectionAwareChunker(target_tokens=50, overlap_tokens=50)


def test_approx_token_count_reasonable() -> None:
    assert 10 <= approx_token_count("Employees are entitled to 20 working days of annual leave.") <= 16


def test_tiny_subsection_merges_backward_into_its_parent() -> None:
    """Regression (seen in the UI): '2.1 Carry Forward' was merged into '3. Sick Leave'."""
    parsed = parse_pdf(build_pdf(leave_policy_sections()), max_chars=1_000_000)
    chunks = SectionAwareChunker(target_tokens=400, overlap_tokens=50, min_tokens=60).chunk(
        parsed.blocks, parsed.body_font_size
    )
    carry = [c for c in chunks if "31 March" in c.text]
    assert len(carry) == 1
    assert carry[0].heading == "2. Annual Leave" and "2.1 Carry Forward:" in carry[0].text
    sick = [c for c in chunks if "sick leave" in c.text.lower()]
    assert all("31 March" not in c.text for c in sick)


def test_single_page_running_header_removed_by_small_print_rule() -> None:
    """Regression (seen in the UI): 8pt running header leaked into the first chunk of 1-page PDFs."""
    parsed = parse_pdf(build_pdf([Section("Overtime", ["Overtime is paid at 1.5 times the rate."])]), max_chars=10_000)
    assert parsed.page_count == 1
    assert "ACME Corporation - Internal Policy" not in " ".join(b.text for b in parsed.blocks)


def test_short_complete_top_level_section_is_not_merged_into_another_topic() -> None:
    """Regression (seen in the UI): '3. Sick Leave' was merged into '4. Contact'."""
    parsed = parse_pdf(build_pdf(leave_policy_sections()), max_chars=1_000_000)
    chunks = SectionAwareChunker(target_tokens=400, overlap_tokens=50, min_tokens=60).chunk(
        parsed.blocks, parsed.body_font_size
    )
    by_heading = {c.heading: c.text for c in chunks}
    assert "sick leave" in by_heading["3. Sick Leave"].lower()
    assert "sick leave" not in by_heading["4. Contact"].lower()
