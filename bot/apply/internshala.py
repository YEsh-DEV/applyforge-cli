"""Internshala application automation with safe login/CAPTCHA/manual handoff."""

from __future__ import annotations

import logging

from bot.apply.base import ApplyResult, BaseApplier

logger = logging.getLogger(__name__)


class InternshalaApplier(BaseApplier):
    """Apply to Internshala postings with cover letter fill and manual safety gates."""

    def _do_apply(
        self, job, resume_pdf_path, cover_letter_text, profile
    ) -> ApplyResult:
        logger.info("Internshala: opening %s at %s", job.raw.title, job.raw.company)
        self._safe_goto(job.raw.apply_url)
        self._random_pause(1.0, 2.5)

        if self._detect_captcha():
            return ApplyResult(
                success=False,
                captcha_detected=True,
                error_message="CAPTCHA detected on Internshala — complete manually",
            )

        cur_url = (getattr(self.page, "url", "") or "").lower()
        if "/login" in cur_url:
            return ApplyResult(
                success=False,
                login_required=True,
                login_domain="internshala.com",
                login_portal_type="internshala",
                error_message="Internshala login required — please sign in via browser",
            )

        apply_btn = self._wait_and_query(
            "a#apply_now_button, button:has-text('Apply now'), a:has-text('Apply now')",
            timeout=6000,
        )
        if not apply_btn:
            return ApplyResult(
                success=False,
                manual_required=True,
                error_message="Internshala Apply button not found — manual apply required",
            )

        apply_btn.click()
        self._random_pause(1.0, 2.0)

        if cover_letter_text:
            self._safe_fill(
                "textarea#cover_letter_text, textarea[name='cover_letter']",
                cover_letter_text,
            )

        submit_btn = self._wait_and_query(
            "button#submit, input#submit, button:has-text('Submit')",
            timeout=4000,
        )
        if submit_btn:
            submit_btn.click()
            self._random_pause(1.5, 2.5)
            return ApplyResult(success=True)

        return ApplyResult(
            success=False,
            manual_required=True,
            error_message="Internshala custom assessment questions detected — submit manually in browser",
        )
