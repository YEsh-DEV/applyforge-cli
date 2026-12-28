"""Evidence-backed Fact Bank loader, indexer, and relevance search."""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from core.schemas import FactBankDocument, FactClaim, FactItem, load_yaml_document
from core.security_guard import wrap_untrusted_content

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9.+#/-]*")


def is_claim_approved(claim: FactClaim) -> bool:
    """Return True iff *claim* is verified and backed by at least one non-empty evidence item."""
    if not claim.verified or not claim.evidence:
        return False
    return any(bool(ev.type.strip()) and bool(ev.reference.strip()) for ev in claim.evidence)


def _is_example_yaml(path: Path) -> bool:
    name = path.name.lower()
    return name.endswith(".example.yaml") or name.endswith(".example.yml")


def _tokenize(text: str) -> set[str]:
    if not text:
        return set()
    return {tok.strip(".,;:!?()[]{}\"'") for tok in _TOKEN_RE.findall(text.lower()) if tok.strip(".,;:!?()[]{}\"'")}


class FactBank:
    """In-memory index of candidate facts and evidence-backed claims."""

    def __init__(self, facts: Iterable[FactItem] = ()) -> None:
        self._facts: dict[str, FactItem] = {}
        self._claims: dict[str, FactClaim] = {}
        self._claim_to_fact_id: dict[str, str] = {}

        for fact in facts:
            if fact.id in self._facts:
                raise ValueError(f"Duplicate fact id: {fact.id}")
            self._facts[fact.id] = fact
            for claim in fact.claims:
                if claim.id in self._claims:
                    raise ValueError(f"Duplicate claim id: {claim.id}")
                self._claims[claim.id] = claim
                self._claim_to_fact_id[claim.id] = fact.id

    @classmethod
    def from_yaml(cls, path: Path | str) -> FactBank:
        """Load a single YAML file (including *.example.yaml when explicitly passed)."""
        file_path = Path(path)
        doc: FactBankDocument = load_yaml_document(file_path, FactBankDocument)
        return cls(doc.facts)

    @classmethod
    def from_files(cls, paths: Iterable[Path | str]) -> FactBank:
        """Load and combine explicitly passed YAML files into one FactBank."""
        all_facts: list[FactItem] = []
        for raw_path in paths:
            file_path = Path(raw_path)
            doc: FactBankDocument = load_yaml_document(file_path, FactBankDocument)
            all_facts.extend(doc.facts)
        return cls(all_facts)

    @classmethod
    def from_directory(cls, facts_dir: Path | str, *, include_examples: bool = False) -> FactBank:
        """Load *.yaml/*.yml files from *facts_dir*, ignoring *.example.yaml by default."""
        directory = Path(facts_dir)
        if not directory.exists():
            return cls()
        if not directory.is_dir():
            raise NotADirectoryError(f"Expected a facts directory, got: {directory}")

        yaml_files = sorted(
            (
                p
                for p in directory.iterdir()
                if p.is_file()
                and p.suffix.lower() in {".yaml", ".yml"}
                and (include_examples or not _is_example_yaml(p))
            ),
            key=lambda p: p.name,
        )
        return cls.from_files(yaml_files)

    def __len__(self) -> int:
        return len(self._facts)

    @property
    def facts(self) -> list[FactItem]:
        """Return all indexed facts in load order."""
        return list(self._facts.values())

    @property
    def claims(self) -> list[FactClaim]:
        """Return all indexed claims in load order."""
        return list(self._claims.values())

    def get_fact(self, fact_id: str) -> FactItem | None:
        """Return the FactItem with *fact_id*, or None if not found."""
        return self._facts.get(fact_id)

    def get_claim(self, claim_id: str) -> FactClaim | None:
        """Return the FactClaim with *claim_id*, or None if not found."""
        return self._claims.get(claim_id)

    def get_fact_for_claim(self, claim_id: str) -> FactItem | None:
        """Return the parent FactItem owning *claim_id*, or None if not found."""
        fact_id = self._claim_to_fact_id.get(claim_id)
        return self._facts.get(fact_id) if fact_id is not None else None

    def get_claim_fact_id(self, claim_id: str) -> str | None:
        """Return the parent FACT_ID for *claim_id*, or None if not found."""
        return self._claim_to_fact_id.get(claim_id)

    def is_claim_approved(self, claim_id: str) -> bool:
        """Return True iff *claim_id* exists, is verified, and has non-empty evidence."""
        claim = self._claims.get(claim_id)
        if claim is None:
            return False
        return is_claim_approved(claim)

    def is_fact_approved(self, fact_id: str) -> bool:
        """Return True iff *fact_id* exists and has at least one approved claim."""
        fact = self._facts.get(fact_id)
        if fact is None:
            return False
        return any(is_claim_approved(claim) for claim in fact.claims)

    def get_approved_claims(self, fact_id: str | None = None) -> list[FactClaim]:
        """Return approved claims (verified=True and non-empty evidence)."""
        if fact_id is not None:
            fact = self._facts.get(fact_id)
            if fact is None:
                return []
            return [c for c in fact.claims if is_claim_approved(c)]
        return [c for c in self._claims.values() if is_claim_approved(c)]

    def get_unapproved_claims(self, fact_id: str | None = None) -> list[FactClaim]:
        """Return unapproved claims (unverified or missing evidence)."""
        if fact_id is not None:
            fact = self._facts.get(fact_id)
            if fact is None:
                return []
            return [c for c in fact.claims if not is_claim_approved(c)]
        return [c for c in self._claims.values() if not is_claim_approved(c)]

    def all_technologies(self, *, approved_only: bool = False) -> list[str]:
        """Return deduplicated sorted technologies across facts."""
        seen: dict[str, str] = {}
        for fact in self._facts.values():
            if approved_only and not self.is_fact_approved(fact.id):
                continue
            for tech in fact.technologies:
                cleaned = tech.strip()
                if not cleaned:
                    continue
                key = cleaned.casefold()
                if key not in seen:
                    seen[key] = cleaned
        return sorted(seen.values(), key=lambda s: (s.casefold(), s))

    def search_relevant(
        self,
        query: str,
        *,
        top_k: int = 10,
        approved_only: bool = True,
        category: str | None = None,
    ) -> list[FactItem]:
        """Search facts relevant to *query* (treated strictly as untrusted data)."""
        if top_k <= 0 or not query or not query.strip():
            return []

        # Isolate external/JD query text as inert data before tokenizing.
        isolated = wrap_untrusted_content("fact_search_query", query)
        cleaned_query = isolated.wrapped_text
        # Strip wrapper tags before tokenizing so tag attributes never pollute search tokens.
        inner_lines = cleaned_query.splitlines()[1:-1]
        query_tokens = _tokenize("\n".join(inner_lines))
        if not query_tokens:
            return []

        scored: list[tuple[float, str, FactItem]] = []
        for fact in self._facts.values():
            if category is not None and fact.category != category:
                continue
            if approved_only and not self.is_fact_approved(fact.id):
                continue

            claims_pool = (
                [c for c in fact.claims if is_claim_approved(c)]
                if approved_only
                else fact.claims
            )

            score = 0.0
            tech_tokens = {t.strip().lower() for t in fact.technologies if t.strip()}
            for tech in tech_tokens:
                if tech in query_tokens or tech in query.lower():
                    score += 3.0

            meta_tokens = _tokenize(f"{fact.title} {fact.company} {fact.institution} {fact.category}")
            score += 2.0 * len(query_tokens & meta_tokens)

            claim_tokens: set[str] = set()
            for claim in claims_pool:
                claim_tokens.update(_tokenize(claim.text))
            score += 1.0 * len(query_tokens & claim_tokens)

            if score > 0.0:
                scored.append((score, fact.id, fact))

        scored.sort(key=lambda item: (-item[0], item[1]))
        return [item[2] for item in scored[:top_k]]


def load_fact_bank(
    source: Path | str | Iterable[Path | str],
    *,
    include_examples: bool = False,
) -> FactBank:
    """Load a FactBank from a directory, a single YAML file, or an iterable of YAML files."""
    if isinstance(source, (Path, str)):
        path = Path(source)
        if path.is_file():
            return FactBank.from_yaml(path)
        return FactBank.from_directory(path, include_examples=include_examples)
    return FactBank.from_files(source)
