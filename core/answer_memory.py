"""Persistent candidate answer memory backed by profile/answer-memory.yaml."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml

from core.schemas import AnswerEntry, AnswerMemoryDocument, load_yaml_document
from core.security_guard import (
    FORBIDDEN_FIELD_NAMES,
    SecurityViolationError,
    assert_no_forbidden_secrets,
)

DEFAULT_ANSWER_MEMORY_PATH = Path("profile/answer-memory.yaml")

_STOP_WORDS: frozenset[str] = frozenset({
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "can",
    "do",
    "does",
    "enter",
    "for",
    "from",
    "have",
    "has",
    "how",
    "in",
    "is",
    "of",
    "on",
    "or",
    "please",
    "provide",
    "that",
    "the",
    "this",
    "to",
    "what",
    "with",
    "you",
    "your",
})

_NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]+")


@dataclass(frozen=True)
class AnswerMatch:
    """Result of matching a form question against stored answer memory."""

    entry: AnswerEntry
    match_type: Literal["exact_id", "exact_question", "token_similarity", "semantic_type"]
    score: float


def _assert_entry_safe(entry: AnswerEntry) -> None:
    """Enforce forbidden-secret and forbidden-ID rules on an AnswerEntry."""
    assert_no_forbidden_secrets(entry.model_dump(), context="answer entry")
    for raw_key in (entry.question_id, entry.semantic_type):
        norm = raw_key.strip().lower().replace("-", "_").replace(" ", "_")
        if norm in FORBIDDEN_FIELD_NAMES:
            raise SecurityViolationError(
                f"Security policy rejected answer entry: forbidden identifier '{raw_key}'"
            )


def normalize_question(text: str) -> str:
    """Normalize question text for deterministic comparison."""
    cleaned = _NON_ALNUM_RE.sub(" ", (text or "").lower())
    return " ".join(cleaned.split())


def tokenize_question(text: str) -> set[str]:
    """Extract informative lowercase keyword tokens from question text."""
    norm = normalize_question(text)
    return {tok for tok in norm.split() if tok and tok not in _STOP_WORDS}


def load_answer_memory(path: Path = DEFAULT_ANSWER_MEMORY_PATH) -> AnswerMemoryDocument:
    """Load AnswerMemoryDocument from YAML, returning empty doc if file is absent."""
    if not path.exists():
        return AnswerMemoryDocument(answers=[])
    doc: AnswerMemoryDocument = load_yaml_document(path, AnswerMemoryDocument)
    for entry in doc.answers:
        _assert_entry_safe(entry)
    return doc


def save_answer_memory(
    doc: AnswerMemoryDocument,
    path: Path = DEFAULT_ANSWER_MEMORY_PATH,
) -> Path:
    """Validate and save AnswerMemoryDocument to YAML without storing secrets."""
    for entry in doc.answers:
        _assert_entry_safe(entry)
    payload = doc.model_dump(mode="json")
    assert_no_forbidden_secrets(payload, context=path.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return path


def upsert_answer_entry(
    doc: AnswerMemoryDocument,
    entry: AnswerEntry,
) -> AnswerMemoryDocument:
    """Insert or update an AnswerEntry by question_id after security validation."""
    _assert_entry_safe(entry)
    updated: list[AnswerEntry] = []
    replaced = False
    target_id = entry.question_id.strip().lower()
    for existing in doc.answers:
        if existing.question_id.strip().lower() == target_id:
            updated.append(entry)
            replaced = True
        else:
            updated.append(existing)
    if not replaced:
        updated.append(entry)
    return AnswerMemoryDocument(answers=updated)


def find_matching_answer(
    doc: AnswerMemoryDocument,
    *,
    question: str = "",
    question_id: str = "",
    semantic_type: str = "",
    min_similarity: float = 0.5,
    include_rejected: bool = False,
) -> AnswerMatch | None:
    """Find the best matching stored answer by question_id, question text, or semantic_type."""
    candidates = [
        entry for entry in doc.answers
        if include_rejected or entry.status != "rejected"
    ]
    if not candidates:
        return None

    norm_qid = (question_id or "").strip().lower()
    if norm_qid:
        for entry in candidates:
            if entry.question_id.strip().lower() == norm_qid:
                return AnswerMatch(entry=entry, match_type="exact_id", score=1.0)

    norm_q = normalize_question(question)
    if norm_q:
        for entry in candidates:
            if normalize_question(entry.question) == norm_q:
                return AnswerMatch(entry=entry, match_type="exact_question", score=0.98)

    q_tokens = tokenize_question(question)
    norm_sem = (semantic_type or "").strip().lower()
    specific_sem = norm_sem not in ("", "general", "unknown")

    best_entry: AnswerEntry | None = None
    best_score = 0.0

    if q_tokens:
        for entry in candidates:
            e_tokens = tokenize_question(entry.question)
            if not e_tokens:
                continue
            overlap = q_tokens & e_tokens
            if not overlap:
                continue
            if len(overlap) < 2 and not (len(q_tokens) == 1 and overlap == q_tokens):
                continue

            jaccard = len(overlap) / len(q_tokens | e_tokens)
            containment = len(overlap) / min(len(q_tokens), len(e_tokens))
            score = 0.55 * jaccard + 0.45 * containment
            if specific_sem and entry.semantic_type.strip().lower() == norm_sem:
                score = min(0.95, score + 0.15)
            if score > best_score:
                best_score = score
                best_entry = entry

    if best_entry is not None and best_score >= min_similarity:
        return AnswerMatch(
            entry=best_entry,
            match_type="token_similarity",
            score=round(best_score, 3),
        )

    if specific_sem:
        for entry in candidates:
            if entry.semantic_type.strip().lower() == norm_sem:
                return AnswerMatch(entry=entry, match_type="semantic_type", score=0.85)

    return None
