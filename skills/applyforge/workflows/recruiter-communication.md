# Workflow: Recruiter & Employer Communication

Use this workflow whenever drafting messages for recruiters, hiring managers, or interviewers. Remember: `auto_send=False` always — ApplyForge prepares reviewable drafts, never sends autonomously.

## 1. Classify Scenario & Define Message Spec

Select the exact scenario from [recruiter-communication.md](../references/recruiter-communication.md):
1. Initial recruiter outreach
2. Internship inquiry
3. Application follow-up
4. Interview availability
5. Interview confirmation
6. Thank-you note
7. Feedback request
8. Rejection response
9. Salary / stipend discussion
10. Professional email with resume attachment

Before drafting, specify:
- **Recipient** (verified name/title or hiring team)
- **Communication purpose** (single goal)
- **Subject line** (`< 60` chars, specific role/topic)
- **Relevant context** (`CompanyResearchReport` `OFFICIAL`/`INDEPENDENT` + application state)
- **Concise verified evidence** (`CLAIM_*` IDs only — never unverified numbers)
- **One clear ask / next step**
- **Sign-off**

## 2. Draft & Polish Using Templates

Start from [recruiter-emails.md](../templates/recruiter-emails.md):
- If the user has `profile/voice/` samples, calibrate sentence length and natural formality without copying unrelated private details.
- Check timezone explicitness (e.g., `IST (UTC+5:30)` alongside interviewer's timezone) for availability/scheduling messages.
- Run the **5-Second Test** and remove filler openings/closings (`"I hope this email finds you well"`, `"As per my last email"`, `"Please find attached"`, generic AI enthusiasm).

## 3. Present Draft for User Send

Show the subject, body, and cited `CLAIM_*` / research sources clearly so the user reviews, edits if desired, and sends manually. Record outcome status via `job_track_application` only after user confirmation.
