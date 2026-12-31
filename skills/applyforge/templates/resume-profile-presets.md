# Resume Profile Structural Presets

Choose section structure based on candidate experience level while preserving FactBank provenance (`CLAIM_*`) and standing user preferences (`profile/profile.yaml`).

---

## 1. Student / Intern / New Graduate
- **LaTeX Template Default:** `classic` or `modern` (1 page maximum)
- **Order:** `# Full Name` -> `## Education` (degree, CGPA/GPA if strong, expected grad year, verified coursework) -> `## Technical Skills` (JD-aligned, grouped) -> `## Projects` (2–3 strongest matching builds) -> `## Experience` (internships / research) -> `## Achievements` / `## Certifications`
- **Bullet budget:** 2 crisp bullets per project/internship (`<= 2` lines each).

## 2. Early-Career Professional (1–5 Years)
- **LaTeX Template Default:** `classic` or `modern` (1 page maximum)
- **Order:** `# Full Name` -> `## Summary` (2–3 lines anchored to target role) -> `## Experience` (3–5 bullets recent role, 2–3 earlier) -> `## Projects` (selected high-signal only) -> `## Technical Skills` -> `## Education`

## 3. Experienced Professional (5+ Years)
- **LaTeX Template Default:** `classic` or `academic` (1–2 pages; if 2 pages, ensure page 2 >= 25% filled)
- **Order:** `# Full Name` -> `## Summary` -> `## Experience` (thematic groupings allowed for long single-company tenures; older roles `> 10` yrs trimmed to 1–2 high-impact bullets) -> `## Technical Skills` -> `## Education` & `## Certifications`

## 4. Technical Specialist (Staff / Research / ML / Security)
- **LaTeX Template Default:** `academic` or `modern` (1–2 pages)
- **Order:** `# Full Name` -> `## Summary` -> `## Architecture & Domain Impact` (verified `CLAIM_*` systems) -> `## Experience` -> `## Publications, Patents & Open Source` -> `## Technical Skills` -> `## Education`

## 5. Management / Leadership (EM / Tech Lead)
- **LaTeX Template Default:** `classic` (1–2 pages)
- **Order:** `# Full Name` -> `## Summary` (org scope & delivery focus) -> `## Experience` (distinguish individual vs. managed-team scope cleanly; never say "managed" when "mentored" applies) -> `## Technical Foundation` -> `## Education`
