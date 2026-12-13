"""Generates realistic policy PDFs for tests and demo data.

Produces bold, larger headings, body paragraphs, a running header and a
footer with page numbers - the layout features the parser and chunker rely on.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field

import pymupdf

PAGE_W, PAGE_H, MARGIN = 595, 842, 60
BODY_SIZE = 10.5
HEADING_SIZES = {1: 16.0, 2: 13.0, 3: 11.5}


@dataclass
class Section:
    heading: str
    paragraphs: list[str] = field(default_factory=list)
    level: int = 1


def build_pdf(
    sections: list[Section],
    *,
    running_header: str | None = "ACME Corporation - Internal Policy",
    footer: str | None = "Confidential - do not distribute",
) -> bytes:
    doc = pymupdf.open()
    state = {"page": None, "y": 0.0}
    width = PAGE_W - 2 * MARGIN

    def new_page() -> None:
        state["page"] = doc.new_page(width=PAGE_W, height=PAGE_H)
        state["y"] = MARGIN + 20

    def write(text: str, size: float, font: str, gap: float) -> None:
        chars_per_line = max(10, int(width / (size * 0.48)))
        height = (math.ceil(len(text) / chars_per_line) + 1) * size * 1.3
        for _ in range(6):
            if state["y"] + height > PAGE_H - MARGIN - 20 and state["y"] > MARGIN + 20:
                new_page()  # only break the page if we are not already at the top
            rect = pymupdf.Rect(MARGIN, state["y"], MARGIN + width, state["y"] + height)
            rc = state["page"].insert_textbox(rect, text, fontsize=size, fontname=font)
            if rc >= 0:
                state["y"] += height - rc + gap
                return
            height *= 1.6
        raise RuntimeError("paragraph too long for one page")

    new_page()
    for sec in sections:
        write(sec.heading, HEADING_SIZES.get(sec.level, BODY_SIZE), "hebo", 4)
        for para in sec.paragraphs:
            write(para, BODY_SIZE, "helv", 6)

    for number, page in enumerate(doc, start=1):
        if running_header:
            page.insert_text((MARGIN, 35), running_header, fontsize=8, fontname="helv")
        if footer:
            page.insert_text((MARGIN, PAGE_H - 25), f"{footer}    Page {number} of {doc.page_count}", fontsize=8, fontname="helv")

    buf = io.BytesIO()
    doc.save(buf, garbage=3, deflate=True)
    doc.close()
    return buf.getvalue()


def build_scanned_pdf(pages: int = 2) -> bytes:
    """Image-only PDF (no text layer) - simulates a scanned document."""
    doc = pymupdf.open()
    for _ in range(pages):
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        page.draw_rect(pymupdf.Rect(100, 100, 400, 300), color=(0, 0, 0), fill=(0.8, 0.8, 0.8))
    data = doc.tobytes()
    doc.close()
    return data


def build_encrypted_pdf() -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Secret policy text", fontsize=12)
    buf = io.BytesIO()
    doc.save(buf, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner-pw", user_pw="user-pw")
    doc.close()
    return buf.getvalue()


def leave_policy_sections(annual_days: int = 20, extra_section: bool = False) -> list[Section]:
    """A leave policy. ``annual_days`` lets tests create v1 (20 days) / v2 (25 days)."""
    sections = [
        Section(
            "1. Purpose",
            [
                "This policy defines the leave entitlements of all permanent employees of ACME Corporation "
                "and the procedure for requesting, approving and recording leave. It applies to every "
                "department unless a department-specific policy states otherwise."
            ],
        ),
        Section(
            "2. Annual Leave",
            [
                f"Every permanent employee is entitled to {annual_days} working days of paid annual leave per "
                "calendar year. Leave accrues monthly from the date of joining and is credited on the first "
                "working day of each month.",
                "Annual leave requests must be submitted through the HR portal at least 7 days in advance and "
                "require the approval of the line manager. Requests for more than 10 consecutive days require "
                "additional approval from the Head of Department.",
            ],
        ),
        Section(
            "2.1 Carry Forward",
            [
                "A maximum of 5 unused annual leave days may be carried forward to the next calendar year. "
                "Carried forward days must be used before 31 March, after which they lapse without compensation."
            ],
            level=2,
        ),
        Section(
            "3. Sick Leave",
            [
                "Employees are entitled to 10 days of paid sick leave per year. A medical certificate is required "
                "for absences longer than 2 consecutive days. Sick leave cannot be carried forward or encashed.",
            ],
        ),
        Section(
            "4. Contact",
            [
                "Questions about this policy should be directed to the HR Officer, Ms. Ayesha Khan, at "
                "ayesha.khan@acme-corp.com or +92 300 1234567. Her CNIC 35202-1234567-1 is on file for "
                "verification purposes only."
            ],
        ),
    ]
    if extra_section:
        sections.append(
            Section(
                "5. Compassionate Leave",
                [
                    "Employees may take up to 3 days of paid compassionate leave on the death of an immediate "
                    "family member. This leave does not reduce the annual leave balance."
                ],
            )
        )
    return sections
