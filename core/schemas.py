"""Typed schemas for candidate profile, evidence-backed fact bank, and answer memory."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator

from core.security_guard import assert_no_forbidden_secrets


class PersonalInfo(BaseModel):
    full_name: str
    email: str
    phone: str = ""
    location: str = ""
    linkedin_url: str = ""
    portfolio_url: str = ""


class EducationSummary(BaseModel):
    degree: str = ""
    specialization: str = ""
    institution: str = ""
    graduation_year: str = ""
    gpa: str = ""


class CandidatePreferences(BaseModel):
    work_types: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    minimum_fit_score: int = Field(default=70, ge=0, le=100)


class ProfileDocument(BaseModel):
    personal: PersonalInfo
    education: EducationSummary = Field(default_factory=EducationSummary)
    preferences: CandidatePreferences = Field(default_factory=CandidatePreferences)

    @model_validator(mode="after")
    def _validate_no_secrets(self) -> ProfileDocument:
        assert_no_forbidden_secrets(self.model_dump(), context="profile.yaml")
        return self


class FactEvidence(BaseModel):
    type: str
    reference: str


class FactClaim(BaseModel):
    id: str = Field(..., min_length=1)
    text: str = Field(..., min_length=1)
    evidence: list[FactEvidence] = Field(default_factory=list)
    verified: bool = False


class FactItem(BaseModel):
    id: str = Field(..., min_length=1)
    category: Literal["education", "experience", "project", "skill", "achievement"]
    title: str = Field(..., min_length=1)
    company: str = ""
    institution: str = ""
    location: str = ""
    dates: str = ""
    technologies: list[str] = Field(default_factory=list)
    claims: list[FactClaim] = Field(default_factory=list)


class FactBankDocument(BaseModel):
    facts: list[FactItem] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_unique_ids_and_no_secrets(self) -> FactBankDocument:
        assert_no_forbidden_secrets(self.model_dump(), context="fact bank")
        seen: set[str] = set()
        for fact in self.facts:
            if fact.id in seen:
                raise ValueError(f"Duplicate fact id: {fact.id}")
            seen.add(fact.id)
        return self


class AnswerEntry(BaseModel):
    question_id: str = Field(..., min_length=1)
    question: str = Field(..., min_length=1)
    semantic_type: str = "general"
    answer: Any = None
    status: Literal["approved", "requires_confirmation", "rejected"] = "requires_confirmation"
    requires_user_confirmation: bool = True


class AnswerMemoryDocument(BaseModel):
    answers: list[AnswerEntry] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_no_secrets(self) -> AnswerMemoryDocument:
        assert_no_forbidden_secrets(self.model_dump(), context="answer-memory.yaml")
        return self


def load_yaml_document(path: Path, model_cls: type[BaseModel]) -> Any:
    """Load and validate a YAML file against *model_cls* without storing secrets."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    assert_no_forbidden_secrets(raw, context=path.name)
    return model_cls.model_validate(raw)
