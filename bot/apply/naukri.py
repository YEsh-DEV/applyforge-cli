"""Naukri job application automation with safe login/CAPTCHA/manual handoff."""

from __future__ import annotations

import logging

from bot.apply.base import ApplyResult, BaseApplier

logger = logging.getLogger(__name__)


class NaukriApplier(BaseApplier):
    """Apply to Naukri postings when directly supported, or hand off cleanly."""

    def _do_apply(
        self, job, resume_pdf_path, cover_letter_text, profile
    ) -> ApplyResult:
        logger.info("Naukri: opening %s at %s", job.raw.title, job.raw.company)
        self._safe_goto(job.raw.apply_url)
        self._random_pause(1.0, 2.5)

        if self._detect_captcha():
            return ApplyResult(
                success=False,
                captcha_detected=True,
                error_message="CAPTCHA detected on Naukri — complete manually in browser",
            )

        current_url = (getattr(self.page, "url", "") or "").lower()
        if any(tok in current_url for tok in ("nlogin", "/login", "mnjuser/login")):
            return ApplyResult(
                success=False,
                login_required=True,
                login_domain="www.naukri.com",
                login_portal_type="naukri",
                error_message="Naukri login required — please sign in via browser",
            )

        # Already applied check
        if self.page.query_selector("button:has-text('Applied'), .already-applied"):
            return ApplyResult(success=True)

        # External company site apply button
        ext_btn = self.page.query_selector(
            "button:has-text('Apply on company site'), "
            "#company-site-button"
        )
        if ext_btn and ext_btn.is_visible():
            return ApplyResult(
                success=False,
                manual_required=True,
                error_message="Naukri redirects to external company portal — manual apply required",
            )

        apply_btn = self._wait_and_query(
            "#apply-button, button.apply-button, button:has-text('Apply')",
            timeout=6000,
        )
        if not apply_btn:
            return ApplyResult(
                success=False,
                manual_required=True,
                error_message="Naukri apply button not found — manual apply required",
            )

        apply_btn.click()
        self._random_pause(1.5, 3.0)

        if self._detect_captcha():
            return ApplyResult(
                success=False,
                captcha_detected=True,
                error_message="CAPTCHA appeared after clicking Apply — complete manually",
            )

        # Check if Naukri opened a screening chatbot/questionnaire modal
        if self.page.query_selector(".chatbot_Drawer, .apply-questions-modal"):
            return ApplyResult(
                success=False,
                manual_required=True,
                error_message="Naukri screening questionnaire opened — review and submit in browser",
            )

        if self.page.query_selector("button:has-text('Applied'), .applied-success, .apply-message"):
            return ApplyResult(success=True)

        return ApplyResult(
            success=False,
            manual_required=True,
            error_message="Could not confirm Naukri submission — please verify in browser",
        )
