"""Tests for formal resume/cover-letter standards and non-fabricating XYZ guidance."""

from __future__ import annotations

import io

import pytest
from reportlab.pdfgen import canvas

from core.ats_validation import validate_cover_letter_format, validate_resume_format
from core.contracts import (
    ATSExtractionReport,
    DocumentBuildMetadata,
    TailoredBullet,
    TailoredDocumentBundle,
)
from core.schemas import (
    EducationSummary,
    FactBankDocument,
    FactClaim,
    FactEvidence,
    FactItem,
    PersonalInfo,
    ProfileDocument,
)
from core.verifier import verify_application_package


def _make_pdf_bytes(lines: list[str]) -> bytes:
    """Create an in-memory single-page PDF via reportlab."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 750
    for line in lines:
        c.drawString(72, y, line)
        y -= 18
    c.showPage()
    c.save()
    return buf.getvalue()


def _qualitative_profile() -> ProfileDocument:
    return ProfileDocument(
        personal=PersonalInfo(
            full_name="Alex Rivera",
            email="alex.rivera@example.com",
            phone="+1-555-0142",
            location="Remote",
        ),
        education=EducationSummary(
            degree="B.S. in Computer Science",
            specialization="Computer Science",
            institution="State University",
            graduation_year="2027",
        ),
    )


def _qualitative_fact_bank() -> FactBankDocument:
    return FactBankDocument(
        facts=[
            FactItem(
                id="EXP_QUAL_001",
                category="experience",
                title="Software Engineering Intern",
                company="Northstar Labs",
                dates="May 2025 - Aug 2025",
                technologies=["Python", "PostgreSQL", "pytest"],
                claims=[
                    FactClaim(
                        id="CLAIM_QUAL_001",
                        text=(
                            "Implemented deterministic ingestion validation checks in Python and PostgreSQL "
                            "with automated pytest coverage across backend API handlers"
                        ),
                        evidence=[FactEvidence(type="pr", reference="PR-204")],
                        verified=True,
                    )
                ],
            ),
            FactItem(
                id="PROJ_QUAL_001",
                category="project",
                title="Document Standards Checker",
                technologies=["Python", "FastAPI"],
                claims=[
                    FactClaim(
                        id="CLAIM_QUAL_002",
                        text="Built FastAPI validation service enforcing structured resume formatting rules",
                        evidence=[FactEvidence(type="repo", reference="github.com/alex/doc-checker")],
                        verified=True,
                    )
                ],
            ),
        ]
    )


def _clean_qualitative_resume_md() -> str:
    return """# Alex Rivera
alex.rivera@example.com | +1-555-0142 | Remote

## Education
B.S. in Computer Science, State University (Expected 2027)

## Technical Skills
Python, PostgreSQL, FastAPI, pytest

## Experience
**Software Engineering Intern** | Northstar Labs | May 2025 - Aug 2025
- Implemented deterministic ingestion validation checks in Python and PostgreSQL with automated pytest coverage across backend API handlers

## Projects
**Document Standards Checker**
- Built FastAPI validation service enforcing structured resume formatting rules
"""


def _clean_formal_cover_letter() -> str:
    return (
        "Dear Hiring Manager,\n\n"
        "I am applying for the Software Engineer Intern position at Northstar Labs as a Computer Science "
        "student graduating in 2027. During my internship work, I implemented deterministic ingestion "
        "validation checks in Python and PostgreSQL with automated pytest coverage across backend API handlers.\n\n"
        "I also built a FastAPI validation service enforcing structured resume formatting rules, which strengthened "
        "my focus on reliable, well-tested engineering workflows. I look forward to bringing this disciplined "
        "approach to your engineering team.\n\n"
        "Sincerely,\n"
        "Alex Rivera\n"
        "alex.rivera@example.com"
    )


def _clean_qualitative_bundle() -> TailoredDocumentBundle:
    return TailoredDocumentBundle(
        resume_markdown=_clean_qualitative_resume_md(),
        cover_letter_text=_clean_formal_cover_letter(),
        bullets=[
            TailoredBullet(
                text=(
                    "Implemented deterministic ingestion validation checks in Python and PostgreSQL "
                    "with automated pytest coverage across backend API handlers"
                ),
                claim_refs=["CLAIM_QUAL_001"],
                fact_ids=["EXP_QUAL_001"],
                technologies_used=["Python", "PostgreSQL", "pytest"],
            ),
            TailoredBullet(
                text="Built FastAPI validation service enforcing structured resume formatting rules",
                claim_refs=["CLAIM_QUAL_002"],
                fact_ids=["PROJ_QUAL_001"],
                technologies_used=["FastAPI"],
            ),
        ],
        metadata=DocumentBuildMetadata(
            fact_ids_used=["EXP_QUAL_001", "PROJ_QUAL_001"],
            claim_refs_used=["CLAIM_QUAL_001", "CLAIM_QUAL_002"],
        ),
    )


class TestResumeFormatStandards:
    @pytest.mark.parametrize(
        "placeholder",
        ["[Company]", "[Role]", "[X]", "[Y]", "[Z]", "[N]", "TBD", "TODO", "PLACEHOLDER"],
    )
    def test_unresolved_placeholder_in_resume_emits_error_and_fails_verifier(self, placeholder: str):
        resume_md = _clean_qualitative_resume_md().replace("Northstar Labs", placeholder)
        issues = validate_resume_format(resume_md)
        errors = [i for i in issues if i.severity == "error"]
        assert errors
        assert any("placeholder" in i.message.lower() for i in errors)

        bundle = _clean_qualitative_bundle()
        bundle.resume_markdown = resume_md
        report = verify_application_package(
            bundle,
            _qualitative_fact_bank(),
            profile=_qualitative_profile(),
        )
        assert report.passed is False
        assert report.deterministic_passed is False

    def test_missing_sections_verbose_bullet_and_excessive_pages_emit_warnings(self):
        long_bullet = "Built Python validation service " + ("with comprehensive test checks " * 10)
        assert len(long_bullet) > 280
        resume_md = f"# Alex Rivera\n\n## Summary\nBackend developer.\n- {long_bullet}\n"

        issues = validate_resume_format(
            resume_md,
            ats_report=ATSExtractionReport(readable=True, char_count=200, page_count=3),
        )
        assert not [i for i in issues if i.severity == "error"]
        warnings = [i.message for i in issues if i.severity == "warning"]
        assert any("standard ATS section heading" in msg for msg in warnings)
        assert any("exceeds 280 characters" in msg for msg in warnings)
        assert any("3 pages" in msg for msg in warnings)

    def test_empty_or_unstructured_resume_emits_error(self):
        assert any(i.severity == "error" for i in validate_resume_format("   \n\t  "))
        assert any(i.severity == "error" for i in validate_resume_format("Plain text with no headings at all."))


class TestCoverLetterFormatStandards:
    def test_empty_cover_letter_skips_cleanly(self):
        assert validate_cover_letter_format("") == []
        assert validate_cover_letter_format("   \n\n  ") == []

    @pytest.mark.parametrize(
        "placeholder",
        ["[Company]", "[Role]", "[X]", "[Y]", "[Z]", "[N]", "TBD", "TODO", "PLACEHOLDER"],
    )
    def test_unresolved_placeholder_in_cover_letter_rejected(self, placeholder: str):
        cl_text = _clean_formal_cover_letter().replace("Northstar Labs", placeholder)
        issues = validate_cover_letter_format(cl_text)
        assert any(i.severity == "error" and "placeholder" in i.message.lower() for i in issues)

        bundle = _clean_qualitative_bundle()
        bundle.cover_letter_text = cl_text
        report = verify_application_package(
            bundle,
            _qualitative_fact_bank(),
            profile=_qualitative_profile(),
        )
        assert report.passed is False
        assert report.deterministic_passed is False

    @pytest.mark.parametrize(
        "greeting",
        ["Hey hiring team,", "Hi there,", "Yo engineering team,", "Sup,", "What's up team,"],
    )
    def test_casual_salutation_rejected(self, greeting: str):
        cl_text = _clean_formal_cover_letter().replace("Dear Hiring Manager,", greeting)
        issues = validate_cover_letter_format(cl_text)
        assert any(i.severity == "error" and "casual greeting" in i.message.lower() for i in issues)

        bundle = _clean_qualitative_bundle()
        bundle.cover_letter_text = cl_text
        report = verify_application_package(
            bundle,
            _qualitative_fact_bank(),
            profile=_qualitative_profile(),
        )
        assert report.passed is False
        assert report.deterministic_passed is False

    def test_substantial_cover_letter_missing_structure_or_too_long_emits_warnings(self):
        single_para_no_salutation_or_closing = (
            "I am writing to express strong interest in joining your engineering team as a backend "
            "developer focused on Python, PostgreSQL, and FastAPI validation systems. My internship "
            "and project experience demonstrate disciplined engineering and thorough automated testing."
        )
        assert len(single_para_no_salutation_or_closing) >= 200
        issues = validate_cover_letter_format(single_para_no_salutation_or_closing)
        assert not [i for i in issues if i.severity == "error"]
        warnings = [i.message for i in issues if i.severity == "warning"]
        assert any("salutation" in msg.lower() for msg in warnings)
        assert any("closing" in msg.lower() for msg in warnings)
        assert any("multi-paragraph" in msg.lower() for msg in warnings)

        over_500_words = (
            "Dear Hiring Manager,\n\n"
            + ("Python PostgreSQL FastAPI engineering validation quality systems testing. " * 65)
            + "\n\nSincerely,\nAlex Rivera"
        )
        long_issues = validate_cover_letter_format(over_500_words)
        assert not [i for i in long_issues if i.severity == "error"]
        assert any(i.severity == "warning" and "500" in i.message for i in long_issues)

    def test_short_legacy_snippet_does_not_emit_substantial_structure_warnings(self):
        snippet = "Excited to contribute Python and PostgreSQL systems engineering."
        assert len(snippet) < 200
        assert validate_cover_letter_format(snippet) == []


class TestEndToEndDocumentStandardsVerification:
    def test_qualitative_resume_without_numeric_metrics_passes_cleanly(self):
        bundle = _clean_qualitative_bundle()
        assert all("%" not in b.text and "$" not in b.text for b in bundle.bullets)
        report = verify_application_package(
            bundle,
            _qualitative_fact_bank(),
            profile=_qualitative_profile(),
        )
        assert report.passed is True
        assert report.deterministic_passed is True
        assert report.issues == []

    def test_clean_one_page_ats_resume_and_three_paragraph_cover_letter_passes(self):
        pdf_bytes = _make_pdf_bytes([
            "Alex Rivera - Software Engineer",
            "Education: B.S. in Computer Science, State University (Expected 2027)",
            "Technical Skills: Python, PostgreSQL, FastAPI, pytest",
            "Implemented deterministic ingestion validation checks in Python and PostgreSQL.",
        ])
        report = verify_application_package(
            _clean_qualitative_bundle(),
            _qualitative_fact_bank(),
            profile=_qualitative_profile(),
            pdf_bytes_or_path=pdf_bytes,
        )
        assert report.passed is True
        assert report.deterministic_passed is True
        assert report.ats_report is not None
        assert report.ats_report.readable is True
        assert report.ats_report.page_count == 1
        assert report.issues == []
