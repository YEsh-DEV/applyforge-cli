# Portal Permissions & Policy Matrix

## 1. Entry Points

- **MCP:** `job_check_policy(url="...", platform="", site_terms_verified=False)`
- **Core:** `core/policy.py:evaluate_portal_policy` (`ApplicationPolicy`, `POLICY_VERSION = "1.0.0"`, frozen/non-overridable)

## 2. Deterministic Portal Matrix

| Portal / Condition | `PortalAction` | Auto-Fill | Submit w/ Approval | Required Handling |
| --- | --- | --- | --- | --- |
| `linkedin`, `naukri` | `PREPARE_ONLY` | No | No | Prepare local tailored package only; user applies manually |
| `indeed` | `NO_AUTOMATED_APPLY` | No | No | Third-party automated Apply prohibited; user applies manually |
| `greenhouse`, `lever`, `ashby`, `workday`, `workable`, `bamboohr`, `paylocity`, `generic_career_page` (`site_terms_verified=False`) | `MANUAL_HANDOFF` | No | No | Verify site terms first or hand off via `ManualHandoffProvider` |
| Same career portals (`site_terms_verified=True`) | `ASSISTED_FILL_ALLOWED` | Yes | Yes (w/ snapshot) | Requires verified docs + SHA-256 `ApprovalSnapshot` |
| `unknown` portal | `MANUAL_HANDOFF` | No | No | Default safe handoff to user |
| `waf_or_http403=True` | `STOP` | No | No | Stop immediately without bypass |
| `captcha_detected=True` | `HUMAN_HANDOFF` | No | No | Pause for user in visible browser; never solve/bypass |
| `mfa_or_oauth_required=True` | `HUMAN_HANDOFF` | No | No | User signs in manually |

## 3. Non-Overridable Automation Flags

`DEFAULT_POLICY` permanently sets:
- `can_solve_captcha = False`
- `can_use_stealth = False`
- `can_spoof_fingerprint = False`
- `can_rotate_proxy = False`
- `can_bypass_security = False`

## 4. Manual Handoff (`providers/manual_handoff.py`)

When `requires_human_handoff` is `True`, `ManualHandoffProvider().prepare(...)` bundles prepared document paths, canonical form drafts, and unresolved questions so the user can complete the submission directly.
