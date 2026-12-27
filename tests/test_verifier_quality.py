"""Tests for ATS PDF validation and deterministic/optional-LLM application verifier."""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from reportlab.pdfgen import canvas

from core.ats_validation import validate_pdf_ats_readability
from core.contracts import (
    DocumentBuildMetadata,
    FormAnswerDraft,
    TailoredBullet,
    TailoredDocumentBundle,
)
from core.schemas import (
    AnswerEntry,
    AnswerMemoryDocument,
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
    """Create a real in-memory PDF via reportlab."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    y = 750
    for line in lines:
        c.drawString(72, y, line)
        y -= 18
    c.showPage()
    c.save()
    return buf.getvalue()


def _sample_profile() -> ProfileDocument:
    return ProfileDocument(
        personal=PersonalInfo(
            full_name="Jane Doe",
            email="jane.doe@example.com",
            phone="+1-555-0199",
            location="Bengaluru, India",
        ),
        education=EducationSummary(
            degree="B.S. / B.Tech",
            specialization="Computer Science",
            institution="Example Institute of Technology",
            graduation_year="2028",
            gpa="3.85",
        ),
    )


def _sample_fact_bank() -> FactBankDocument:
    return FactBankDocument(
        facts=[
            FactItem(
                id="EXP_001",
                category="experience",
                title="Software Engineering Intern",
                company="Acme Systems",
                dates="May 2025 - Aug 2025",
                technologies=["Python", "PostgreSQL", "Docker"],
                claims=[
                    FactClaim(
                        id="CLAIM_EXP_001",
                        text=(
                            "Reduced API p95 latency by 42% using Python 3.11 and PostgreSQL "
                            "while serving 15,000 requests per second and saving $120K annually"
                        ),
                        evidence=[FactEvidence(type="pr", reference="PR-101")],
                        verified=True,
                    ),
                    FactClaim(
                        id="CLAIM_EXP_UNVERIFIED",
                        text="Migrated legacy service to Rust and GraphQL",
                        evidence=[],
                        verified=False,
                    ),
                ],
            ),
            FactItem(
                id="PROJ_001",
                category="project",
                title="Telemetry Collector",
                technologies=["FastAPI", "Redis"],
                claims=[
                    FactClaim(
                        id="CLAIM_PROJ_001",
                        text="Built FastAPI ingestion service backed by Redis handling 2x traffic spikes",
                        evidence=[FactEvidence(type="repo", reference="github.com/jane/telemetry")],
                        verified=True,
                    )
                ],
            ),
            FactItem(
                id="UNVERIFIED_SKILL",
                category="skill",
                title="Experimental Stack",
                technologies=["Rust", "GraphQL"],
                claims=[
                    FactClaim(
                        id="CLAIM_UNVERIFIED_SKILL",
                        text="Explored Rust and GraphQL in local sandbox",
                        evidence=[],
                        verified=False,
                    )
                ],
            ),
        ]
    )


def _sample_answer_memory() -> AnswerMemoryDocument:
    return AnswerMemoryDocument(
        answers=[
            AnswerEntry(
                question_id="work_auth",
                question="Are you legally authorized to work without sponsorship?",
                semantic_type="work_authorization",
                answer="No",
                status="approved",
                requires_user_confirmation=False,
            ),
            AnswerEntry(
                question_id="notice",
                question="What is your notice period?",
                semantic_type="notice_period",
                answer="30 days",
                status="approved",
                requires_user_confirmation=False,
            ),
            AnswerEntry(
                question_id="grad_year",
                question="Expected graduation year?",
                semantic_type="graduation_year",
                answer="2028",
                status="approved",
                requires_user_confirmation=False,
            ),
            AnswerEntry(
                question_id="rejected_q",
                question="Outdated question",
                semantic_type="relocation",
                answer="No",
                status="rejected",
                requires_user_confirmation=True,
            ),
        ]
    )


def _valid_bundle() -> TailoredDocumentBundle:
    resume_md = """# Jane Doe
jane.doe@example.com | +1-555-0199

## Education
B.Tech in Computer Science, Example Institute of Technology (Expected 2028)
GPA: 3.85/4.0

## Experience
- Reduced API p95 latency by 42% using Python 3.11 and Postgres, serving 15,000 RPS and saving $120,000 annually
- Built FastAPI service backed by Redis handling 2x traffic spikes over HTTP/2

## Skills
Python, PostgreSQL, Docker, FastAPI, Redis
"""
    cover_letter = (
        "Dear Hiring Team,\n\n"
        "As a Computer Science student graduating in 2028, I would love to go further with Acme. "
        "At Acme Systems I cut API latency by 42% with Python and PostgreSQL. "
        "I am available after a 30 days notice period.\n\n"
        "Best,\nJane Doe\njane.doe@example.com"
    )
    return TailoredDocumentBundle(
        resume_markdown=resume_md,
        cover_letter_text=cover_letter,
        bullets=[
            TailoredBullet(
                text="Reduced API p95 latency by 42% using Python 3.11 and Postgres, serving 15,000 RPS and saving $120,000 annually",
                claim_refs=["CLAIM_EXP_001"],
                fact_ids=["EXP_001"],
                technologies_used=["Python", "PostgreSQL"],
            ),
            TailoredBullet(
                text="Built FastAPI service backed by Redis handling 2x traffic spikes over HTTP/2",
                claim_refs=["CLAIM_PROJ_001"],
                fact_ids=["PROJ_001"],
                technologies_used=["FastAPI", "Redis"],
            ),
        ],
        metadata=DocumentBuildMetadata(
            fact_ids_used=["EXP_001", "PROJ_001"],
            claim_refs_used=["CLAIM_EXP_001", "CLAIM_PROJ_001"],
        ),
    )


class TestATSValidation:
    def test_valid_pdf_bytes_and_path(self, tmp_path: Path):
        pdf_bytes = _make_pdf_bytes([
            "Jane Doe - Software Engineer",
            "Python, PostgreSQL, Docker, FastAPI",
            "Reduced API latency by 42 percent across production services.",
        ])
        report_bytes = validate_pdf_ats_readability(pdf_bytes)
        assert report_bytes.readable is True
        assert report_bytes.page_count == 1
        assert report_bytes.char_count > 40
        assert "Jane Doe" in report_bytes.extracted_preview
        assert report_bytes.warnings == []

        pdf_file = tmp_path / "resume.pdf"
        pdf_file.write_bytes(pdf_bytes)
        report_path = validate_pdf_ats_readability(pdf_file)
        assert report_path.readable is True
        assert report_path.char_count == report_bytes.char_count

    def test_blank_pdf_is_unreadable(self):
        blank_pdf = _make_pdf_bytes([])
        report = validate_pdf_ats_readability(blank_pdf)
        assert report.readable is False
        assert report.page_count == 1
        assert report.char_count == 0
        assert any("No extractable text" in w for w in report.warnings)

    def test_empty_corrupt_and_missing_pdf(self, tmp_path: Path):
        assert validate_pdf_ats_readability(b"").readable is False
        assert validate_pdf_ats_readability(b"not a real pdf").readable is False
        assert validate_pdf_ats_readability(tmp_path / "missing.pdf").readable is False

    def test_garbled_and_cid_pdf_text_rejected(self):
        mock_page = MagicMock()
        mock_page.extract_text.return_value = "\ufffd\ufffd\ufffd\ufffd\ufffd (cid:12)(cid:44)(cid:91) abc"
        mock_reader = MagicMock()
        mock_reader.is_encrypted = False
        mock_reader.pages = [mock_page]

        with patch("PyPDF2.PdfReader", return_value=mock_reader):
            report = validate_pdf_ats_readability(b"%PDF-1.4 mock")

        assert report.readable is False
        assert any("replacement or garbled" in w or "CID" in w for w in report.warnings)

    def test_encrypted_pdf_rejected_and_multipage_blank_page_warns(self):
        enc_reader = MagicMock()
        enc_reader.is_encrypted = True
        enc_reader.decrypt.return_value = 0
        with patch("PyPDF2.PdfReader", return_value=enc_reader):
            enc_report = validate_pdf_ats_readability(b"%PDF-1.4 encrypted")
        assert enc_report.readable is False
        assert any("encrypted" in w.lower() for w in enc_report.warnings)

        p1 = MagicMock()
        p1.extract_text.return_value = "Jane Doe - Python Engineer with PostgreSQL experience"
        p2 = MagicMock()
        p2.extract_text.return_value = ""
        mp_reader = MagicMock()
        mp_reader.is_encrypted = False
        mp_reader.pages = [p1, p2]
        with patch("PyPDF2.PdfReader", return_value=mp_reader):
            mp_report = validate_pdf_ats_readability(b"%PDF-1.4 multipage")
        assert mp_report.readable is True
        assert mp_report.page_count == 2
        assert any("Page 2" in w for w in mp_report.warnings)


class TestDeterministicVerifier:
    def test_valid_package_passes_without_llm_key(self):
        pdf_bytes = _make_pdf_bytes([
            "Jane Doe - Computer Science",
            "Reduced API p95 latency by 42% using Python and PostgreSQL.",
        ])
        report = verify_application_package(
            _valid_bundle(),
            _sample_fact_bank(),
            profile=_sample_profile(),
            answer_memory=_sample_answer_memory(),
            proposed_answers={"work_auth": "No", "notice": "30 days", "grad_year": "2028"},
            pdf_bytes_or_path=pdf_bytes,
        )
        assert report.passed is True
        assert report.deterministic_passed is True
        assert report.llm_verifier_passed is None
        assert report.ats_report is not None
        assert report.ats_report.readable is True
        assert not [i for i in report.issues if i.severity == "error"]

    def test_supports_dict_and_duck_typed_fact_bank(self):
        fb_dict = _sample_fact_bank().model_dump()
        duck_fb = SimpleNamespace(facts=[SimpleNamespace(**f) for f in fb_dict["facts"]])
        bundle_dict = _valid_bundle().model_dump()

        report_dict = verify_application_package(bundle_dict, fb_dict, profile=_sample_profile().model_dump())
        report_duck = verify_application_package(bundle_dict, duck_fb)
        assert report_dict.passed is True
        assert report_duck.passed is True

    def test_unsupported_missing_and_unverified_claims_fail(self):
        bundle = _valid_bundle()
        bundle.bullets = [
            TailoredBullet(
                text="Built distributed scheduler with Python",
                claim_refs=[],
                fact_ids=[],
                technologies_used=["Python"],
            ),
            TailoredBullet(
                text="Migrated legacy service",
                claim_refs=["CLAIM_EXP_UNVERIFIED"],
                fact_ids=["EXP_001"],
            ),
            TailoredBullet(
                text="Invented bullet",
                claim_refs=["NON_EXISTENT_CLAIM"],
                fact_ids=["NON_EXISTENT_FACT"],
            ),
        ]
        report = verify_application_package(bundle, _sample_fact_bank(), profile=_sample_profile())
        assert report.passed is False
        assert report.deterministic_passed is False
        claim_errors = [i for i in report.issues if i.category == "claim" and i.severity == "error"]
        assert len(claim_errors) >= 4

    def test_empty_bullets_with_markdown_bullets_fails(self):
        bundle = _valid_bundle()
        bundle.bullets = []
        bundle.metadata = DocumentBuildMetadata()
        report = verify_application_package(bundle, _sample_fact_bank(), profile=_sample_profile())
        assert report.passed is False
        assert any(i.category == "claim" for i in report.issues)

    def test_invented_metrics_fail_in_resume_bullet_and_cover_letter(self):
        bundle = _valid_bundle()
        bundle.bullets[0] = TailoredBullet(
            text="Reduced API p95 latency by 65% and saved $500K annually",
            claim_refs=["CLAIM_EXP_001"],
            fact_ids=["EXP_001"],
            technologies_used=["Python", "PostgreSQL"],
        )
        bundle.resume_markdown = bundle.resume_markdown.replace("42%", "65%").replace("$120,000", "$500K")
        bundle.cover_letter_text += "\nI also boosted conversion by 3x and 25%."

        report = verify_application_package(
            bundle,
            _sample_fact_bank(),
            profile=_sample_profile(),
            answer_memory=_sample_answer_memory(),
        )
        assert report.passed is False
        metric_errors = [i for i in report.issues if i.category == "metric" and i.severity == "error"]
        assert len(metric_errors) >= 3

    def test_invented_and_unverified_technologies_fail(self):
        bundle = _valid_bundle()
        bundle.bullets[0].technologies_used.append("Kubernetes")
        bundle.resume_markdown += "\nKubernetes, Rust, GraphQL\n"

        report = verify_application_package(bundle, _sample_fact_bank(), profile=_sample_profile())
        assert report.passed is False
        tech_msgs = " | ".join(i.message for i in report.issues if i.category == "technology")
        assert "Kubernetes" in tech_msgs or "kubernetes" in tech_msgs
        assert "rust" in tech_msgs
        assert "graphql" in tech_msgs

    def test_graduation_and_degree_inconsistencies_fail(self):
        bundle = _valid_bundle()
        bundle.resume_markdown = bundle.resume_markdown.replace("Expected 2028", "Expected 2026").replace(
            "B.Tech", "M.S."
        )
        bundle.cover_letter_text = bundle.cover_letter_text.replace("graduating in 2028", "graduating in 2027")

        bad_memory = _sample_answer_memory()
        bad_memory.answers[2].answer = "2025"

        report = verify_application_package(
            bundle,
            _sample_fact_bank(),
            profile=_sample_profile(),
            answer_memory=bad_memory,
        )
        assert report.passed is False
        edu_errors = [i for i in report.issues if i.category == "education" and i.severity == "error"]
        assert len(edu_errors) >= 4

    def test_invalid_answer_memory_references_and_consistency_fail(self):
        bundle = _valid_bundle()
        bundle.cover_letter_text = (
            "I am legally authorized to work without sponsorship and available immediately.\n"
            "Contact me at wrong.email@example.com"
        )
        drafts = [
            FormAnswerDraft(
                field_id="f1",
                label="Relocation",
                semantic_type="relocation",
                proposed_value="Yes",
                source="answer_memory:missing_qid",
            ),
            FormAnswerDraft(
                field_id="f2",
                label="Old Question",
                semantic_type="relocation",
                proposed_value="Yes",
                source="answer_memory:rejected_q",
            ),
            FormAnswerDraft(
                field_id="work_auth",
                label="Work Authorization",
                semantic_type="work_authorization",
                proposed_value="Yes",
                source="answer_memory:work_auth",
            ),
        ]
        report = verify_application_package(
            bundle,
            _sample_fact_bank(),
            profile=_sample_profile(),
            answer_memory=_sample_answer_memory(),
            proposed_answers=drafts,
        )
        assert report.passed is False
        consistency_errors = [
            i for i in report.issues if i.category == "consistency" and i.severity == "error"
        ]
        assert len(consistency_errors) >= 5

    def test_unreadable_pdf_fails_package_verification(self):
        blank_pdf = _make_pdf_bytes([])
        report = verify_application_package(
            _valid_bundle(),
            _sample_fact_bank(),
            profile=_sample_profile(),
            pdf_bytes_or_path=blank_pdf,
        )
        assert report.passed is False
        assert report.ats_report is not None
        assert report.ats_report.readable is False
        assert any(i.category == "ats_pdf" and i.severity == "error" for i in report.issues)

    def test_bundle_answer_refs_and_conflicting_notice_period_in_memory(self):
        bundle_dict = _valid_bundle().model_dump()
        bundle_dict["metadata"]["answer_refs"] = ["unknown_answer_ref"]
        bundle_dict["cover_letter_text"] = bundle_dict["cover_letter_text"].replace(
            "30 days notice period", "2 weeks notice period"
        )
        bad_memory = _sample_answer_memory()
        bad_memory.answers.append(
            AnswerEntry(
                question_id="notice_dup",
                question="Notice period?",
                semantic_type="notice_period",
                answer="60 days",
                status="approved",
                requires_user_confirmation=False,
            )
        )
        report = verify_application_package(
            bundle_dict,
            _sample_fact_bank(),
            profile=_sample_profile(),
            answer_memory=bad_memory,
        )
        assert report.passed is False
        msgs = " | ".join(i.message for i in report.issues if i.category == "consistency")
        assert "Invalid answer-memory reference" in msgs
        assert "Conflicting answer-memory entries" in msgs
        assert "notice period" in msgs.lower()


class TestOptionalLLMVerifierBoundary:
    def test_llm_pass_cannot_override_deterministic_failure(self):
        bundle = _valid_bundle()
        bundle.bullets[0].claim_refs = ["NON_EXISTENT"]

        class AlwaysPassLLM:
            def verify(self, *args, **kwargs):
                assert "untrusted_context" in kwargs
                assert '<untrusted_data source="resume_markdown"' in kwargs["untrusted_context"]["resume_markdown"]
                return True

        report_obj = verify_application_package(
            bundle,
            _sample_fact_bank(),
            profile=_sample_profile(),
            llm_verifier=AlwaysPassLLM(),
        )
        assert report_obj.deterministic_passed is False
        assert report_obj.llm_verifier_passed is True
        assert report_obj.passed is False

        report_fn = verify_application_package(
            bundle,
            _sample_fact_bank(),
            profile=_sample_profile(),
            llm_verify_fn=lambda *_args, **_kwargs: True,
        )
        assert report_fn.deterministic_passed is False
        assert report_fn.llm_verifier_passed is True
        assert report_fn.passed is False

    def test_llm_failure_fails_package_even_when_deterministic_passes(self):
        report = verify_application_package(
            _valid_bundle(),
            _sample_fact_bank(),
            profile=_sample_profile(),
            llm_verify_fn=lambda *_args, **_kwargs: (False, ["Tone mismatch detected by LLM"]),
        )
        assert report.deterministic_passed is True
        assert report.llm_verifier_passed is False
        assert report.passed is False
        assert any("Tone mismatch" in i.message for i in report.issues)
