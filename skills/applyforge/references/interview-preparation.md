# Interview Preparation

## 1. Authorized Inputs

Ground every interview preparation brief in verified local records:
- **Candidate FactBank & Profile:** `job_get_context` (`applyforge context`), `profile/profile.yaml`, and approved claims (`verified: true`) in `profile/facts/*.yaml`.
- **Employer Intelligence:** Stored `CompanyResearchReport` from `job_research` (`applyforge research`), keeping only `OFFICIAL` / `INDEPENDENT` claims as verified facts.
- **Role Analysis:** Required vs. preferred skills, honest gaps, and Fit Gate breakdown (`job_score` / `applyforge score`).

---

## 2. Story Banking & Multi-Length STAR Framework

*(Adapted with MIT attribution from `Paramchoudhary/ResumeSkills/interview-prep-generator` and `mzupan/tech-resume/references/interview.md`)*:

1. **Map Claims Across 5 Core Competency Buckets:**
   - **Leadership / Ownership** (team coordination, architectural decisions, unblocking releases)
   - **Problem Solving / Debugging** (root-cause analysis, performance/concurrency profiling, trade-offs)
   - **Collaboration / Conflict** (code reviews, cross-team alignment, disagreement resolution)
   - **Technical Achievement** (`CLAIM_*`-backed measurable outcome or qualitative scope)
   - **Failure / Growth** (real mistake, verified post-mortem, what changed permanently)
2. **Enforce Personal Action Separation (`"I"` vs `"we"`):**
   - Explicitly separate what **the candidate** built/decided/tested from what teammates did (`"In a 4-person team, I implemented..."`).
3. **Prepare 3 Lengths Per Primary Story:**
   - **Full (`~2 min`):** Situation -> Task -> Individual Action -> Technical Trade-off -> Verified Result.
   - **Short (`~60 sec`):** Concise headline + key decision + outcome.
   - **One-liner (`~15 sec`):** Anchor summary for rapid screening probes.

---

## 3. Difficult Questions, Gaps & Questions to Ask

- **Honest Gap Framing:** For missing `confirmed_failures` / skills identified in Fit Gate, prepare truthful framing (closest verified project + concrete ramp-up plan) without overclaiming production years.
- **Weakness / Mistake Questions:** Use a genuine non-disqualifying technical growth area plus verified steps already taken.
- **Salary / Stipend Questions:** Deflect politely until scope/band is clear (`"Could you share the budgeted range for this role?"`) unless local compensation confirmation is explicitly approved.
- **Company-Specific Questions to Ask (Tailored by Interviewer):**
  - *Hiring Manager:* Team's next 90-day milestone and success bar (`OFFICIAL` roadmap context).
  - *Engineering Peer:* Architecture trade-offs, testing/observability workflow, code review culture.
  - *Executive / Lead:* Strategic technical bottlenecks identified from `use-the-product` & `official` announcements.
