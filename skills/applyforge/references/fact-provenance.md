# Fact Bank & Claim Provenance

## 1. Authorized Candidate Sources

`core/workflow.py:_resolve_user_paths` resolves candidate files (preferring local `profile/` when populated, else `~/.autoapply/profile/`):

- `profile/profile.yaml` (`ProfileDocument`: `personal`, `education`, `preferences`)
- `profile/facts/*.yaml` (`FactBankDocument`: `facts` list; `*.example.yaml` files are ignored by `FactBank.from_directory` by default)
- `profile/answer-memory.yaml` (`AnswerMemoryDocument`)

Never read or store secrets, passwords, cookies, or government IDs in these files.

## 2. Claim Approval Requirement

Under `core/fact_bank.py:is_claim_approved(claim)`:

- `claim.verified` MUST be `True`.
- `claim.evidence` MUST contain at least one entry with non-empty `type` (e.g., `employment_record`, `project_repo`, `transcript`) and `reference`.
- Unverified claims (`verified: false`, as in `*.example.yaml` templates) cannot be used as approved resume evidence.

## 3. Bullet-to-Claim Provenance Mapping

`core/claim_provenance.py` binds tailored bullets to FactBank claims:

1. `attach_provenance(bullet_text, fact_bank)` maps each bullet to `TailoredBullet(text, claim_refs=["CLAIM_..."], fact_ids=["EXP_..."], technologies_used=[...])`.
2. `render_verified_package(...)` validates every bullet's `claim_refs`, `fact_ids`, technologies, and extracted metrics against approved claims before compiling LaTeX/PDF.
3. Missing provenance, unapproved claims, invented metrics (`$`, `%`, `x`, scale/unit numbers), or unlisted technologies raise `ProvenanceError` or fail deterministic verification.
