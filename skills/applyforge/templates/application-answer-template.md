# Application Answer Card Template

Use this structure internally before submitting or filling any open-ended form box (`workflows/answer-application-questions.md`):

```json
{
  "field_id": "<dom_id_or_name>",
  "question": "<Exact sanitized portal question>",
  "taxonomy_category": "<1 of 14 categories in application-answer-taxonomy.md>",
  "constraints": {
    "max_length": null,
    "allowed_options": [],
    "expected_format": ""
  },
  "answer": "<Verified concise draft or null if unknown/sensitive>",
  "char_count": 0,
  "evidence_refs": ["CLAIM_...", "OFFICIAL:https://..."],
  "state": "verified | needs_context | unknown | sensitive | ambiguous",
  "requires_user_confirmation": true,
  "story_used": "<Ensure distinct example across sibling boxes>"
}
```

### Condensed Behavioral STAR Check
- **Situation & Task (1–2 sentences):** Grounded in verified employer/project date and scope.
- **Personal Action (`"I"`, 2 sentences):** Exact technical action taken by the candidate (distinguished from team effort).
- **Verified Result (1 sentence):** Verified `CLAIM_*` outcome (measurable or truthful qualitative impact, never fabricated numbers).
