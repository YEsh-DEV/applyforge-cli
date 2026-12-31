import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import readline from 'node:readline';
import { chromium } from 'playwright';

const CHALLENGE_MARKERS = [
  'cf-browser-verification',
  'just a moment...',
  'verify you are human',
  'g-recaptcha',
  'hcaptcha',
  'turnstile',
];

function findExecutable(browser) {
  if (process.env.APPLYFORGE_BROWSER_EXECUTABLE) {
    return process.env.APPLYFORGE_BROWSER_EXECUTABLE;
  }
  const cacheDir = path.join(process.env.HOME || '', '.cache', 'ms-playwright');
  if (fs.existsSync(cacheDir)) {
    const entries = fs.readdirSync(cacheDir).filter((d) => d.startsWith('chromium-')).sort().reverse();
    for (const dir of entries) {
      for (const rel of ['chrome-linux64/chrome', 'chrome-linux/chrome']) {
        const candidate = path.join(cacheDir, dir, rel);
        if (fs.existsSync(candidate)) return candidate;
      }
    }
  }
  if (browser === 'chrome' && fs.existsSync('/usr/bin/google-chrome-stable')) {
    return '/usr/bin/google-chrome-stable';
  }
  return undefined;
}

function canonicalFieldKey(raw) {
  const s = (raw || '').trim();
  if (s.startsWith('input_files_input_')) return 'input_files_resume_upload';
  return s;
}

function canonicalFieldsHash(fields) {
  const norm = fields
    .map((f) => JSON.stringify({
      label: canonicalFieldKey(f.label),
      name: canonicalFieldKey(f.name),
      required: Boolean(f.required),
      type: (f.type || '').trim().toLowerCase(),
    }))
    .sort();
  // Note: uses same key-sorted JSON fingerprint structure used by applyforge-policy
  const payload = JSON.stringify(norm.map((s) => JSON.parse(s)));
  return crypto.createHash('sha256').update(payload).digest('hex');
}

async function extractDomFields(page) {
  return page.evaluate(() => {
    const els = Array.from(document.querySelectorAll('input, select, textarea'));
    const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
    const out = [];
    for (const el of els) {
      const tag = el.tagName.toLowerCase();
      const type = (el.getAttribute('type') || (tag === 'textarea' ? 'textarea' : tag)).toLowerCase();
      if (['hidden', 'submit', 'button', 'reset', 'image'].includes(type)) continue;
      let label = '';
      if (el.labels && el.labels.length > 0) label = clean(el.labels[0].innerText);
      if (!label && el.getAttribute('aria-labelledby')) {
        const ref = document.getElementById(el.getAttribute('aria-labelledby'));
        if (ref) label = clean(ref.innerText);
      }
      if (!label) {
        const grp = el.closest('[data-automation-id="questionItem"], [role="listitem"], label, [role="group"], .application-question, .field');
        if (grp) {
          const lbl = grp.querySelector('[data-automation-id="questionTitle"], [data-automation-id="questionTitleText"], .application-label, label, legend');
          if (lbl) label = clean(lbl.innerText);
        }
      }
      if (!label) {
        label = clean(
          el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('name') || el.getAttribute('id')
        );
      }
      const options =
        tag === 'select'
          ? Array.from(el.options || []).map((o) => clean(o.textContent || o.value)).filter(Boolean)
          : [];
      const maxLen = el.getAttribute('maxlength');
      const max_length = maxLen && /^\d+$/.test(maxLen) ? parseInt(maxLen, 10) : null;
      const name = clean(el.getAttribute('name') || el.getAttribute('id') || label);
      if (!name && !label) continue;
      out.push({
        name,
        label,
        type,
        required: Boolean(el.required || el.getAttribute('aria-required') === 'true'),
        options,
        max_length,
        taxonomy_category: '',
        sensitive: false,
      });
    }
    return out;
  });
}

async function handleRequest(req) {
  const cmd = req.command || 'inspect';
  const url = req.url || '';
  const profileDir = req.profile_dir;
  if (!profileDir) {
    return { blocked: true, action: 'stop', reason: 'Isolated profile_dir is required', fields: [], filled_count: 0, submitted: false };
  }
  fs.mkdirSync(profileDir, { recursive: true, mode: 0o700 });

  const executablePath = findExecutable(req.browser || 'chromium');
  const launchOpts = {
    headless: Boolean(req.headless),
    viewport: { width: 1280, height: 800 },
    args: ['--no-first-run', '--no-default-browser-check'],
    timeout: 30000,
  };
  if (executablePath) launchOpts.executablePath = executablePath;

  let context = null;
  try {
    context = await chromium.launchPersistentContext(profileDir, launchOpts);
    const page = context.pages()[0] || (await context.newPage());
    const resp = await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 30000 });
    const status = resp ? resp.status() : 200;
    if ([401, 403, 429].includes(status)) {
      return {
        blocked: true,
        action: 'stop',
        reason: `Portal returned HTTP ${status}; manual browser handoff required.`,
        portal_url: url,
        fields: [],
        dom_fingerprint_sha256: '',
        filled_count: 0,
        unanswered_labels: [],
        submitted: false,
      };
    }

    try {
      await page.waitForSelector('input, textarea, select', { timeout: 5000 });
    } catch {
      // page may be static text or challenge page
    }

    const bodyText = ((await page.innerText('body').catch(() => '')) || '').toLowerCase();
    if (CHALLENGE_MARKERS.some((m) => bodyText.includes(m))) {
      return {
        blocked: true,
        action: 'human_handoff',
        reason: 'Anti-bot or CAPTCHA challenge detected; pausing for manual user completion.',
        portal_url: url,
        fields: [],
        dom_fingerprint_sha256: '',
        filled_count: 0,
        unanswered_labels: [],
        submitted: false,
      };
    }

    // Ensure virtualized SPA forms (e.g. Microsoft Forms) mount lower sections before DOM extraction
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight)).catch(() => {});
    await page.waitForTimeout(350);
    await page.evaluate(() => window.scrollTo(0, 0)).catch(() => {});

    const fields = await extractDomFields(page);
    const domHash = canonicalFieldsHash(fields);

    if (cmd === 'inspect') {
      return {
        blocked: false,
        action: 'assisted_fill_allowed',
        reason: 'Form controls inspected cleanly without clicking Submit.',
        portal_url: url,
        fields,
        dom_fingerprint_sha256: domHash,
        filled_count: 0,
        unanswered_labels: [],
        submitted: false,
      };
    }

    if (cmd === 'prefill') {
      if (Array.isArray(req.expected_fields) && req.expected_fields.length > 0) {
        const expectedHash = canonicalFieldsHash(req.expected_fields);
        if (expectedHash !== domHash) {
          return {
            blocked: true,
            action: 'human_handoff',
            reason: 'Live DOM fields drifted from reviewed FormReviewToken; refusing to prefill.',
            portal_url: url,
            fields,
            dom_fingerprint_sha256: domHash,
            filled_count: 0,
            unanswered_labels: [],
            submitted: false,
          };
        }
      }

      const toFill = req.fields_to_fill || {};
      const uploads = req.file_uploads || {};
      let filledCount = 0;
      const unansweredLabels = [];

      for (const field of fields) {
        if (field.type === 'file') {
          const uploadPath = field.name.toLowerCase().includes('cover')
            ? uploads.cover_letter
            : uploads.resume;
          if (uploadPath && fs.existsSync(uploadPath)) {
            let loc = page.locator(`input[type="file"][name="${field.name}"], input[type="file"][id="${field.name}"]`).first();
            if ((await loc.count()) === 0 && !field.name.toLowerCase().includes('cover')) {
              loc = page.locator('input[type="file"]').first();
            }
            if ((await loc.count()) > 0) {
              await loc.setInputFiles(uploadPath);
              filledCount += 1;
              continue;
            }
          }
          if (field.required) unansweredLabels.push(field.label || field.name);
          continue;
        }

        const val = toFill[field.name] ?? toFill[field.label];
        if (val !== undefined && val !== null && String(val).length > 0) {
          let el = null;
          if (field.type === 'radio' || field.type === 'checkbox') {
            const escLbl = (field.label || '').replace(/"/g, '');
            const byAttr = page.locator(`input[type="${field.type}"][name="${field.name}"][value="${escLbl}"], input[type="${field.type}"][aria-label="${escLbl}"]`).first();
            if ((await byAttr.count()) > 0) {
              el = byAttr;
            }
          }
          if (!el) {
            el = page.locator(`[name="${field.name}"], [id="${field.name}"]`).first();
          }
          if ((await el.count()) === 0 && field.label) {
            const escRx = field.label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/\s+/g, '\\s*');
            const qItem = page.locator('[data-automation-id="questionItem"], [role="listitem"]', { hasText: new RegExp(escRx, 'i') }).first();
            if ((await qItem.count()) > 0) {
              if (field.type === 'radio' || field.type === 'checkbox') {
                el = qItem.locator(`input[type="${field.type}"]`).first();
              } else {
                el = qItem.locator('input, textarea, select').first();
              }
            }
          }
          if ((await el.count()) > 0) {
            if (field.type === 'select') {
              await el.selectOption({ label: String(val) }).catch(() => el.selectOption(String(val)));
              filledCount += 1;
              continue;
            } else if (field.type === 'checkbox' || field.type === 'radio') {
              const yes = val === true || ['true', '1'].includes(String(val).toLowerCase()) || String(val) === field.label;
              if (yes) {
                await el.check({ force: true });
                filledCount += 1;
                continue;
              }
            } else {
              await el.fill(String(val));
              filledCount += 1;
              continue;
            }
          }
        }
        if (field.required) unansweredLabels.push(field.label || field.name);
      }

      // Highlight remaining unanswered required inputs without clicking any Submit control
      await page.evaluate((names) => {
        for (const el of document.querySelectorAll('input, select, textarea')) {
          const key = el.getAttribute('name') || el.getAttribute('id') || '';
          if (names.includes(key)) {
            el.style.outline = '2px solid #f59e0b';
          }
        }
      }, unansweredLabels);

      if (process.env.APPLYFORGE_SCREENSHOT_PATH) {
        await page.screenshot({ path: process.env.APPLYFORGE_SCREENSHOT_PATH, fullPage: true }).catch(() => {});
      }

      if (req.keep_open_ms && Number(req.keep_open_ms) > 0 && !req.headless) {
        await page.waitForTimeout(Math.min(Number(req.keep_open_ms), 60000));
      }

      return {
        blocked: false,
        action: 'prefill_paused',
        reason: 'Approved fields prefilled and paused cleanly. NEVER clicked Submit.',
        portal_url: url,
        fields,
        dom_fingerprint_sha256: domHash,
        filled_count: filledCount,
        unanswered_labels: unansweredLabels,
        submitted: false,
      };
    }

    return {
      blocked: true,
      action: 'stop',
      reason: `Unsupported sidecar command '${cmd}'`,
      portal_url: url,
      fields: [],
      dom_fingerprint_sha256: '',
      filled_count: 0,
      unanswered_labels: [],
      submitted: false,
    };
  } finally {
    if (context) {
      await context.close().catch(() => {});
    }
  }
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
for await (const line of rl) {
  if (!line.trim()) continue;
  try {
    const req = JSON.parse(line);
    const out = await handleRequest(req);
    process.stdout.write(`${JSON.stringify(out)}\n`);
  } catch (err) {
    process.stdout.write(
      `${JSON.stringify({ blocked: true, action: 'stop', reason: String(err), fields: [], filled_count: 0, submitted: false })}\n`
    );
  }
}
