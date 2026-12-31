# Recruiter & Employer Communication

*(Adapted with MIT attribution from `amanattar/email-drafter` alongside ApplyForge's `auto_send=False` and FactBank invariants.)*

## 1. Non-Negotiable Operational Rules

- **Draft-only by default (`auto_send=False`):** Prepare messages cleanly for the candidate to review and send. Never send external emails, LinkedIn DMs, or portal replies autonomously.
- **Truth & FactBank grounding:** Cite only verified achievements, availability, dates, and URLs from `ProfileDocument`, `FactBank`, and `SourceTier.OFFICIAL`/`INDEPENDENT` employer research. Never invent mutual connections or false enthusiasm.
- **Voice preservation without leakage:** When the user provides writing samples (`profile/voice/`), match sentence cadence and politeness without copying unrelated private email/message text.

---

## 2. Ten Supported Communication Scenarios

See [recruiter-communication.md](../workflows/recruiter-communication.md) and [recruiter-emails.md](../templates/recruiter-emails.md) for templates and workflow steps:

1. **Initial recruiter outreach** (cold/warm reach-out to recruiter or hiring lead)
2. **Internship inquiry** (university/seasonal window, verified coursework + 1–2 top projects, no conflict declaration note if applicable)
3. **Application follow-up** (polite nudge after 5–7 business days; 1 concrete anchor detail)
4. **Interview availability** (clear date/time windows with **explicit timezone** e.g. `IST (UTC+5:30)`)
5. **Interview confirmation** (acknowledge slot, platform/link readiness, timezone parity)
6. **Thank-you note** (within 24h post-interview; 1 specific technical topic actually discussed)
7. **Feedback request** (brief gracious note after late-stage rejection, no pressure/entitlement)
8. **Rejection response** (courteous grace leaving the door open; 3–4 sentences max)
9. **Salary / stipend discussion** (defer until scope/level verified, or anchor strictly to user-approved expectations/market band)
10. **Professional email with resume attachment** (tight 3-paragraph pitch + clear subject `Application: [Exact Role] — [Candidate Name]` + clean PDF filename)

---

## 3. Mandatory Message Elements & Quality Tests

Every draft must define explicitly:
- **Recipient** (name/role when known, otherwise team title)
- **Communication purpose** (1 clear goal)
- **Subject line** (`< 60` characters when email applies; specific role/topic)
- **Relevant context** (passes the **5-second test**: first 2 sentences make topic + context clear)
- **Concise verified evidence** (1–2 concrete `CLAIM_*` accomplishments, never a full resume dump)
- **Single clear ask / next step** (easy to answer yes/no or pick a slot)
- **Appropriate sign-off** (`Best regards,` / `Sincerely,` + candidate full name + verified contact/GitHub)

### Style & Anti-Slop Rules
- Use clear, respectful, natural professional English; cut filler by ~30–50%.
- **Ban generic AI-sounding phrases and outdated templates:**
  - Never open with `"I hope this email finds you well"`, `"I hope you're having a wonderful week"`, `"To Whom It May Concern"`, or `"As per my last email"`.
  - Never write `"I am deeply passionate"`, `"synergy"`, `"tapestry"`, `"testament"`, `"delighted and honored"`, or fake familiarity (`"huge fan of everything you've ever built"`).
  - Never beg (`"just bumping this to the top of your inbox again"`) or invent urgency on cold outreach.
