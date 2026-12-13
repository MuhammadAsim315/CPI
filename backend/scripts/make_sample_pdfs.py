"""Generate demo policy PDFs into ./samples (DEVELOPMENT ONLY).

    python -m scripts.make_sample_pdfs

Includes a v1 -> v2 pair (incremental re-indexing demo), a PII-rich document
(redaction demo) and a deliberate cross-document contradiction
(travel policy vs leave policy) for Module (iv) Conflict Detection.
"""

from __future__ import annotations

from pathlib import Path

from tests.pdf_factory import Section, build_pdf, leave_policy_sections

OUT = Path("samples")


def main() -> None:
    OUT.mkdir(exist_ok=True)
    docs = {
        "leave_policy_v1.pdf": build_pdf(leave_policy_sections(annual_days=20)),
        "leave_policy_v2.pdf": build_pdf(leave_policy_sections(annual_days=25, extra_section=True)),
        "remote_work_policy.pdf": build_pdf(
            [
                Section("1. Eligibility", ["Employees who have completed their probation period may work remotely "
                                           "for up to 2 days per week with the approval of their line manager."]),
                Section("2. Equipment", ["The company provides a laptop and a VPN token. Personal devices must not "
                                         "be used to access confidential documents."]),
                Section("3. Working Hours", ["Remote employees must be reachable between 10:00 and 16:00 PKT and "
                                             "must record their hours in the attendance system daily."]),
            ]
        ),
        "finance_travel_policy.pdf": build_pdf(
            [
                Section("1. Scope", ["This policy applies to employees of the Finance department travelling on "
                                     "company business within Pakistan and abroad."]),
                Section("2. Daily Allowance", ["The daily allowance for domestic travel is PKR 8,000 and for "
                                               "international travel USD 120. Receipts are required for all "
                                               "claims above PKR 5,000."]),
                # deliberate contradiction with leave_policy_v1 (20 days) for Module (iv)
                Section("3. Leave During Travel", ["Finance employees are entitled to 18 working days of paid "
                                                   "annual leave per calendar year; travel days do not count as "
                                                   "leave."]),
                Section("4. Approvals", ["Claims must be approved by Mr. Bilal Ahmed (Finance Controller), "
                                         "bilal.ahmed@acme-corp.com, within 15 days of return."]),
            ]
        ),
        "it_security_policy.pdf": build_pdf(
            [
                Section("1. Passwords", ["Passwords must be at least 14 characters and rotated every 90 days. "
                                         "Multi-factor authentication is mandatory for all remote access."]),
                Section("2. Incident Response", ["Security incidents must be reported to the SOC within 1 hour on "
                                                 "+92 51 111 222 333. The core firewall at 10.20.0.1 must never "
                                                 "be reconfigured without a change ticket."]),
            ]
        ),
    }
    for name, data in docs.items():
        (OUT / name).write_bytes(data)
        print(f"wrote {OUT / name} ({len(data):,} bytes)")


if __name__ == "__main__":
    main()
