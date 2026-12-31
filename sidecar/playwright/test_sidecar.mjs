import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';

const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'af-sidecar-'));
const profileDir = path.join(tmpDir, 'browser_profile');
const resumePdf = path.join(tmpDir, 'resume.pdf');
fs.writeFileSync(resumePdf, '%PDF-1.4\n%%EOF\n');

const htmlForm = `<!doctype html><html><body>
<form action="/submit" method="POST">
  <label for="full_name">Full Name</label><input id="full_name" name="full_name" type="text" required />
  <label for="email">Email</label><input id="email" name="email" type="email" required />
  <label for="work_auth">Work Auth</label><input id="work_auth" name="work_auth" type="text" required />
  <label for="resume">Resume</label><input id="resume" name="resume" type="file" />
  <button id="submit_btn" type="submit" onclick="window.__submitted = true; return false;">Submit Application</button>
</form>
</body></html>`;

const htmlCaptcha = `<!doctype html><html><body><div>Just a moment... verify you are human (turnstile)</div></body></html>`;

const server = http.createServer((req, res) => {
  if (req.url === '/captcha') {
    res.writeHead(200, { 'Content-Type': 'text/html' });
    res.end(htmlCaptcha);
    return;
  }
  res.writeHead(200, { 'Content-Type': 'text/html' });
  res.end(htmlForm);
});

await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
const { port } = server.address();

async function runSidecar(payload) {
  return new Promise((resolve, reject) => {
    const proc = spawn('node', ['sidecar/playwright/index.mjs'], {
      stdio: ['pipe', 'pipe', 'pipe'],
    });
    let stdout = '';
    let stderr = '';
    proc.stdout.on('data', (d) => { stdout += d.toString(); });
    proc.stderr.on('data', (d) => { stderr += d.toString(); });
    proc.on('error', reject);
    proc.on('close', (code) => {
      try {
        assert.equal(code, 0, stderr);
        resolve(JSON.parse(stdout.trim().split('\n')[0]));
      } catch (e) {
        reject(e);
      }
    });
    proc.stdin.end(`${JSON.stringify(payload)}\n`);
  });
}

try {
  const inspected = await runSidecar({
    command: 'inspect',
    url: `http://127.0.0.1:${port}/apply`,
    profile_dir: profileDir,
    headless: true,
  });
  assert.equal(inspected.blocked, false);
  assert.equal(inspected.fields.length, 4);
  assert.equal(inspected.submitted, false);

  const prefilled = await runSidecar({
    command: 'prefill',
    url: `http://127.0.0.1:${port}/apply`,
    profile_dir: profileDir,
    headless: true,
    expected_fields: inspected.fields,
    fields_to_fill: { full_name: 'Riley Synthetic', email: 'riley@example.com' },
    file_uploads: { resume: resumePdf },
  });
  assert.equal(prefilled.blocked, false);
  assert.equal(prefilled.submitted, false);
  assert.equal(prefilled.filled_count, 3); // full_name, email, resume
  assert.ok(prefilled.unanswered_labels.includes('Work Auth'));

  const drifted = await runSidecar({
    command: 'prefill',
    url: `http://127.0.0.1:${port}/apply`,
    profile_dir: profileDir,
    headless: true,
    expected_fields: [{ name: 'tampered', label: 'Tampered', type: 'text', required: true }],
    fields_to_fill: { full_name: 'Riley Synthetic' },
  });
  assert.equal(drifted.blocked, true);
  assert.equal(drifted.submitted, false);

  const gated = await runSidecar({
    command: 'inspect',
    url: `http://127.0.0.1:${port}/captcha`,
    profile_dir: profileDir,
    headless: true,
  });
  assert.equal(gated.blocked, true);
  assert.equal(gated.action, 'human_handoff');
  assert.equal(gated.submitted, false);

  console.log('SIDECAR_TESTS_OK=4/4');
} finally {
  server.close();
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
