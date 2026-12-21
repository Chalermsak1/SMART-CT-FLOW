// Accessibility check of the rendered UI with axe-core (WCAG 2.0/2.1/2.2 A and AA rules), in server mode and in the
// offline demo: sign-in dialog, the three views, the forms and dialogs staff use most, the referral case, message and
// reply dialogs, the department rules and the printable downtime list.
//
// Needs the UI proxying to a running backend with the synthetic demo users (same setup as e2e:backend).
// Env: E2E_BASE, DEMO_PW (default SmartCT-demo-2026). axe finds roughly a third to a half of WCAG issues; screen
// reader and keyboard walkthroughs are still needed (see docs/DEMO.md).
import { createRequire } from 'node:module';
import { BASE, OUT, finish, info, ok, startBrowser, step } from './lib.mjs';

const PW = process.env.DEMO_PW ?? 'SmartCT-demo-2026';
const AXE = createRequire(import.meta.url).resolve('axe-core/axe.min.js');
const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];
// The UI's Content-Security-Policy (nginx) rightly refuses injected scripts, axe included: bypass it for this
// audit only. e2e:backend runs with the policy enforced.
// Reduced motion makes colour transitions instant (src/index.css), so axe never samples a button half-way between
// two states (a 200 ms transition once read as 2.55:1 contrast). The colours checked are the same end states.
const { browser, page, errors } = await startBrowser({ bypassCSP: true, reducedMotion: 'reduce' });

/** Run axe on the page (or one element) and report every violation with its rule, impact and first targets. */
async function audit(name, selector) {
  if (!(await page.evaluate(() => 'axe' in window))) await page.addScriptTag({ path: AXE });
  // Measure settled colours: wait for running CSS transitions/animations (not infinite ones like pulse dots).
  await page.evaluate(() =>
    Promise.all(document.getAnimations().filter((a) => a.effect?.getTiming().iterations !== Infinity).map((a) => a.finished.catch(() => {}))),
  );
  const res = await page.evaluate(
    async ({ selector, tags }) => {
      const r = await window.axe.run(selector ? document.querySelector(selector) : document, { runOnly: { type: 'tag', values: tags }, resultTypes: ['violations'] });
      const pairs = (v) => {
        // color-contrast: distinct foreground/background pairs, so a palette fix can target the tokens involved
        const seen = {};
        for (const n of v.nodes) {
          const d = n.any[0]?.data;
          if (d?.fgColor) {
            const k = `${d.fgColor} on ${d.bgColor} = ${d.contrastRatio}:1 (${d.fontSize})`;
            seen[k] = (seen[k] ?? 0) + 1;
          }
        }
        return Object.entries(seen).map(([k, c]) => `${c}× ${k}`);
      };
      return r.violations.map((v) => ({ id: v.id, impact: v.impact, help: v.help, n: v.nodes.length, targets: v.nodes.slice(0, 3).map((n) => n.target.join(' ')), pairs: pairs(v), summary: v.nodes[0]?.failureSummary?.split('\n').slice(0, 2).join(' ') }));
    },
    { selector, tags: TAGS },
  );
  ok(res.length === 0, `${name}: ${res.length ? res.map((v) => `${v.id} (${v.impact}, ${v.n})`).join(', ') : 'no axe violations'}`);
  for (const v of res) {
    info(`${v.id} — ${v.help}`);
    for (const p of v.pairs) info(`   ${p}`);
    for (const t of v.targets) info(`   at ${t}`);
    if (!v.pairs.length && v.summary) info(`   ${v.summary}`);
  }
}

await page.goto(BASE, { waitUntil: 'networkidle' });
const signIn = page.getByRole('dialog', { name: /Sign in to Smart CT Flow/ });
await signIn.waitFor({ timeout: 15000 });
await step(page, 'sign-in', () => audit('sign-in dialog'));

await step(page, 'server-views', async () => {
  await signIn.getByLabel('Username').fill('radtech');
  await signIn.getByLabel('Password').fill(PW);
  await signIn.getByRole('button', { name: 'Sign in' }).click();
  const live = page.locator('#panel-live');
  await live.getByText('Queue · approved schedule').first().waitFor({ timeout: 20000 });
  await audit('server · live orchestrator');
  await live.getByRole('button', { name: /Version history/ }).click();
  await live.getByRole('button', { name: 'Report downtime for CT-1' }).click();
  await page.waitForTimeout(500);
  await audit('server · version history + downtime form open');
  await live.getByRole('button', { name: 'Register emergency' }).click();
  const em = page.getByRole('dialog').filter({ hasText: 'Register Emergency' });
  await em.getByRole('radio', { name: /Pre-alert \(on the way\)/ }).click();
  await em.getByText('AI recommended').waitFor({ timeout: 30000 });
  await audit('server · emergency pre-alert dialog', '[role="dialog"]');
  await em.getByRole('button', { name: 'Cancel' }).click();
  await page.click('#tab-twin');
  await page.locator('#panel-twin').getByText('Shadow Mode').first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(800);
  await audit('server · digital twin + shadow mode', '#panel-twin');
  await page.click('#tab-predictor');
  await page.locator('#panel-predictor').getByText('Prediction accuracy').first().waitFor({ timeout: 20000 });
  await audit('server · AI predictor', '#panel-predictor');
  await page.screenshot({ path: `${OUT}/a11y-server.png` });
  await page.click('#tab-live');
  await page.getByRole('button', { name: 'Sign out' }).click();
});

/** An API caller for one user. A browser sign-out of the same user revokes its token: it signs in again once. */
async function apiAs(user) {
  const signIn = async () => {
    const r = await fetch(new URL('api/v1/auth/login', BASE), { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ username: user, password: PW }) });
    return (await r.json()).access_token;
  };
  let token = await signIn();
  const send = (method, path, body) =>
    fetch(new URL(`api/v1/${path}`, BASE), { method, headers: { 'content-type': 'application/json', authorization: `Bearer ${token}` }, body: body ? JSON.stringify(body) : undefined });
  return async (method, path, body) => {
    const r = await send(method, path, body);
    if (r.status !== 401) return r;
    token = await signIn();
    return send(method, path, body);
  };
}

await step(page, 'manager-views', async () => {
  // Department managers see the room controls: the add-room form, and Remove on a room they added (paused, so no
  // patient is sent to the room before it is removed again).
  const call = await apiAs('radiologist');
  await (await apiAs('radtech'))('POST', 'simulation/pause');
  const added = await call('POST', 'machines', { id: 'CT-3', name: 'CT-3 Complex (audit)', lane: 'complex', ae_title: 'CT3' });
  try {
    ok(added.status === 201, `CT-3 added for the audit (${added.status})`);
    await signIn.waitFor({ timeout: 10000 });
    await signIn.getByLabel('Username').fill('radiologist');
    await signIn.getByLabel('Password').fill(PW);
    await signIn.getByRole('button', { name: 'Sign in' }).click();
    await page.locator('#panel-live').getByText('Queue · approved schedule').first().waitFor({ timeout: 20000 });
    await page.click('#tab-predictor');
    const pr = page.locator('#panel-predictor');
    await pr.getByRole('group', { name: 'Add a CT room' }).waitFor({ timeout: 20000 });
    await pr.getByRole('button', { name: 'Remove CT-3' }).waitFor({ timeout: 10000 });
    await audit('server · AI predictor as radiologist (add-room form, Remove CT-3)', '#panel-predictor');
    await page.click('#tab-live');
    await page.getByRole('button', { name: 'Sign out' }).click();
  } finally {
    info(`CT-3 removed after the audit: ${(await call('DELETE', 'machines/CT-3')).status}`);
    await (await apiAs('radtech'))('POST', 'simulation/start');
  }
});

// Stage 0–1 views: the referral message and reply dialogs, the case (readiness card, timeline), the department
// rules and referral measures, and the printable downtime list (rendered with print media).
await step(page, 'referral-views', async () => {
  const a = await apiAs('coordinator.a');
  const b = await apiAs('coordinator.b');
  await (await apiAs('radtech'))('POST', 'simulation/pause');
  try {
    const made = await (await a('POST', 'transfers', { referring_code: 'HOSP-A', protocol: 'cta', contrast: true, urgency: 'urgent' })).json();
    ok((await b('POST', `transfers/${made.id}/accept`, { accepting_physician: 'Dr. Audit (synthetic)' })).status === 200, `${made.code} accepted for the audit`);
    const login = async (user) => {
      await signIn.waitFor({ timeout: 10000 });
      await signIn.getByLabel('Username').fill(user);
      await signIn.getByLabel('Password').fill(PW);
      await signIn.getByRole('button', { name: 'Sign in' }).click();
      await page.getByRole('button', { name: 'Sign out' }).waitFor({ timeout: 20000 });
    };
    const live = page.locator('#panel-live');
    await login('coordinator.b');
    await live.getByRole('tab', { name: new RegExp(made.code) }).click();
    await live.getByRole('button', { name: 'Send what we need' }).click();
    const send = page.getByRole('dialog').filter({ hasText: 'Message to the referring hospital' });
    // the message loads after the dialog opens: audit once it is in (and Copy / Mark as sent are enabled)
    await page.waitForFunction(() => (document.querySelector('[role="dialog"] textarea')?.value ?? '').length > 0, null, { timeout: 15000 });
    await send.getByRole('button', { name: 'Mark as sent' }).and(page.locator(':enabled')).waitFor({ timeout: 10000 });
    await audit('server · referral message dialog', '[role="dialog"]');
    await send.getByRole('button', { name: 'Close dialog' }).click();
    await live.getByRole('button', { name: 'Paste reply' }).click();
    const paste = page.getByRole('dialog').filter({ hasText: 'Paste the reply from the referring hospital' });
    await paste.getByLabel('Reply text').fill(`${made.code}\nน้ำหนัก: 72 กก.\nเคยแพ้/มีปฏิกิริยาต่อสารทึบรังสี: ไม่ทราบ`);
    await paste.getByRole('button', { name: 'Read reply' }).click();
    await paste.getByRole('checkbox', { name: 'Use Weight' }).waitFor({ timeout: 15000 });
    await audit('server · pasted reply read, before saving', '[role="dialog"]');
    await paste.getByRole('button', { name: 'Close dialog' }).click();
    await live.getByRole('button', { name: `Open case ${made.code}` }).click();
    const card = page.getByRole('dialog').filter({ hasText: `Patient ${made.code}` });
    await card.getByRole('button', { name: 'Add — Weight' }).click();
    await card.getByLabel('Weight (kg)').waitFor({ timeout: 10000 });
    await audit('server · case dialog (readiness card with a form open, timeline)', '[role="dialog"]');
    await card.getByRole('button', { name: 'Close dialog' }).click();
    await page.getByRole('button', { name: 'Sign out' }).click();

    await login('radiologist');
    await live.getByText('Department rules', { exact: true }).click();
    await live.getByText('Referral measures', { exact: true }).click();
    await live.getByText(/Example defaults|Saved by the department/).first().waitFor({ timeout: 15000 });
    await audit('server · live view with department rules and referral measures open');
    await page.evaluate(() => { window.print = () => {}; });
    await page.getByRole('button', { name: 'Print downtime list' }).click();
    await page.emulateMedia({ media: 'print' });
    await page.locator('.downtime-print').getByText('Downtime list — CT department').waitFor({ timeout: 10000 });
    await audit('server · printable downtime list (print media)', '.downtime-print');
    await page.emulateMedia({ media: 'screen' });
    await page.getByRole('button', { name: 'Sign out' }).click();
  } finally {
    await (await apiAs('radtech'))('POST', 'simulation/start');
  }
});

await step(page, 'demo-views', async () => {
  await signIn.waitFor({ timeout: 10000 });
  await signIn.getByRole('button', { name: 'Continue with offline demo' }).click();
  const live = page.locator('#panel-live');
  await live.getByRole('button', { name: 'Register emergency' }).waitFor({ timeout: 10000 });
  await audit('demo · live orchestrator');
  await live.getByRole('button', { name: 'Pause' }).click();
  await live.getByRole('button', { name: 'Register emergency' }).click();
  await page.getByRole('dialog').waitFor({ timeout: 5000 });
  await audit('demo · emergency approval dialog');
  await page.keyboard.press('Escape');
  await page.click('#tab-twin');
  await page.locator('#panel-twin').getByText('Waiting time — before vs after').waitFor({ timeout: 20000 });
  await page.waitForTimeout(800);
  await audit('demo · digital twin', '#panel-twin');
  await page.click('#tab-predictor');
  await page.waitForTimeout(500);
  await audit('demo · AI predictor', '#panel-predictor');
});

await finish(browser, errors, [/WebSocket/, /status of 40[19]/, /ERR_CONNECTION_REFUSED/]);
