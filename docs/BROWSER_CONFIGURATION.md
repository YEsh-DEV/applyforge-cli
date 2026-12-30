# ApplyForge Browser Engine Configuration

ApplyForge uses Playwright to run a local browser session when inspecting permitted career pages or assisting with form preparation. All browser automation preserves portal policies, CAPTCHA/MFA human handoff, and WAF/403 stop behavior without stealth patches or anti-detection evasion.

## 1. Supported Engines

| Engine | Env value | Default | Notes |
| --- | --- | --- | --- |
| Playwright Chromium | `chromium` | **Yes** | Recommended baseline; uses Playwright-managed Chromium with system Chromium fallback |
| Google Chrome | `chrome` | Optional | Discovers system Chrome across Linux, macOS, and Windows |
| Brave Browser | `brave` | Optional | Discovers system Brave; see Brave Shields note below |

## 2. Environment Variables & Config

```bash
APPLYFORGE_BROWSER=chromium              # chromium | brave | chrome
APPLYFORGE_BROWSER_EXECUTABLE=           # optional explicit binary path
APPLYFORGE_BROWSER_HEADLESS=false        # false = visible interactive session (default for review/watch)
APPLYFORGE_BROWSER_PROFILE=              # optional ApplyForge-owned profile dir
```

Typed defaults live in `config/settings.py::BrowserConfig` (`engine`, `executable_path`, `headless`, `profile_dir`, `launch_timeout_ms=30000`, `navigation_timeout_ms=30000`).

Run browser and environment diagnostics at any time:

```bash
applyforge doctor
```

## 3. Profile Isolation & Privacy

- ApplyForge creates its own persistent browser directory at `~/.autoapply/browser_profile/` (or `$APPLYFORGE_DATA_DIR/browser_profile/`, or `APPLYFORGE_BROWSER_PROFILE`).
- `bot/browser.py::validate_isolated_profile_dir()` refuses to attach to everyday user browser profiles (`~/.config/google-chrome`, `~/.config/BraveSoftware`, Windows `User Data`, macOS `Application Support/...`).
- Closing a session shuts down Playwright cleanly without deleting the isolated ApplyForge profile.
- Cookies, local storage, session storage, and credentials are never exported into prompts or LLM tool outputs.

## 4. Security & Portal Policy Invariants

Changing `APPLYFORGE_BROWSER` **never** changes portal permission rules:

- **LinkedIn / Naukri:** `PREPARE_ONLY` (prepare documents and answers; candidate submits manually)
- **Indeed:** `NO_AUTOMATED_APPLY`
- **Unknown portals:** `MANUAL_HANDOFF` by default
- **CAPTCHA / MFA / Google login:** `HUMAN_HANDOFF`
- **WAF / Cloudflare / HTTP 403:** Immediate `STOP`
- **Out of scope (prohibited in codebase):** `--disable-blink-features=AutomationControlled`, `ignore_default_args=["--enable-automation"]`, fingerprint spoofing, proxy rotation, and CAPTCHA solvers.

## 5. Brave Shields Compatibility Note

Brave is optional and not installed/verified by default in every Linux environment. When selecting `APPLYFORGE_BROWSER=brave`:

- Do **not** weaken Brave privacy protections automatically.
- Some embedded ATS widgets or cross-site CSRFs may be affected by strict Shields tracker blocking; if a career page renders empty or fails validation under Brave, inspect interactively and fall back to `APPLYFORGE_BROWSER=chromium` or `MANUAL_HANDOFF`.

## 6. Local Benchmarks (Measured on Reference Linux Host)

Measured against a deterministic local HTTP 5-field mock ATS page (`127.0.0.1`, Playwright `1.x`, Linux x86_64):

| Mode / Engine | Binary Source | Launch Time | Cold DOM + Extract | Warm Reload | Fields Extracted |
| --- | --- | --- | --- | --- | --- |
| HTTP-first (`requests.get`) | Python `requests` (no browser) | — | **3.21 ms** avg | — | N/A (HTML fetch only) |
| `chromium` (headless) | Playwright Chromium (`chromium-1259`) | 1,259.16 ms | 91.22 ms | 28.91 ms | 5 / 5 |
| `chrome` (headless) | `/usr/bin/google-chrome-stable` | 1,230.55 ms | 85.63 ms | 43.81 ms | 5 / 5 |
| `brave` | Not installed on reference host | Not benchmarked | Not benchmarked | Not benchmarked | Covered via mocked unit tests |

**Recommendations from measurements:**
- Prefer HTTP-first retrieval (`3.21 ms`) for static job descriptions and ATS public JSON APIs where no JS rendering is needed.
- Reuse persistent contexts inside interactive workflows to avoid repeated `~1.2 s` browser cold starts (`91 ms` cold -> `29 ms` warm navigation).
- Keep `chromium` as default until Brave is explicitly installed and verified for your target portals.
