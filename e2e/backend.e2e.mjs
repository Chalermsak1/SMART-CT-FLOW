// Server-mode browser checks: sign-in, live data, emergency propose → approve across roles, rollback, downtime,
// clinical priority, transfer workflow, notifications, Shadow Mode, twin/predictor server panels, adding and removing
// a CT room, reconnection, offline-demo fallback.
//
// Needs the UI (vite dev/preview or nginx) proxying to a running backend with the synthetic demo users.
// Env: E2E_BASE, DEMO_PW (default SmartCT-demo-2026), optional E2E_STOP_CMD / E2E_START_CMD to exercise a server
// restart (e.g. "docker stop smart-ct-flow-backend-1" / "docker start smart-ct-flow-backend-1").
import { execSync } from 'node:child_process';
import { BASE, OUT, finish, info, ok, section, startBrowser, step, text } from './lib.mjs';

const PW = process.env.DEMO_PW ?? 'SmartCT-demo-2026';
const { browser, page, errors } = await startBrowser();
const live = page.locator('#panel-live');

// Signing a user out (in the browser) revokes every session of that user on the server, API tokens included, so a
// token taken before a browser sign-out of the same user is refused afterwards: sign in again once and retry.
const tokenUser = new Map();
async function apiLogin(user) {
  const r = await fetch(new URL('api/v1/auth/login', BASE), { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ username: user, password: PW }) });
  if (!r.ok) throw new Error(`API login failed for ${user}: ${r.status}`);
  const token = (await r.json()).access_token;
  tokenUser.set(token, user);
  return token;
}
async function apiCall(token, method, path, body, retried = false) {
  const r = await fetch(new URL(`api/v1/${path}`, BASE), { method, headers: { 'content-type': 'application/json', authorization: `Bearer ${token}` }, body: body ? JSON.stringify(body) : undefined });
  if (r.status === 401 && !retried && tokenUser.has(token)) return apiCall(await apiLogin(tokenUser.get(token)), method, path, body, true);
  return { status: r.status, body: await r.json().catch(() => null) };
}

async function login(user) {
  // recover from a step that failed before signing out
  if (await page.getByRole('button', { name: 'Sign out' }).isVisible().catch(() => false)) await logout();
  const dlg = page.getByRole('dialog', { name: /Sign in to Smart CT Flow/ });
  await dlg.waitFor({ timeout: 10000 });
  await dlg.getByLabel('Username').fill(user);
  await dlg.getByLabel('Password').fill(PW);
  await dlg.getByRole('button', { name: 'Sign in' }).click();
  await dlg.waitFor({ state: 'hidden', timeout: 20000 });
  await page.getByRole('button', { name: 'Sign out' }).waitFor({ timeout: 20000 });
  await live.getByRole('heading', { level: 1 }).waitFor({ timeout: 20000 });
}
async function logout() {
  await page.getByRole('button', { name: 'Sign out' }).click();
}
const approvals = () => section(page, live, 'Schedule Approvals');
/** Run fn with the simulated clock paused. The simulation keeps running otherwise, and a patient who starts between
 *  a routing preview and its approval makes the server refuse the stale approval (409). That recovery is tested in
 *  the radiologist step; the steps that use this test what comes after the approval. */
async function withClockPaused(fn) {
  const ctl = await apiLogin('radtech');
  await apiCall(ctl, 'POST', 'simulation/pause');
  try {
    return await fn();
  } finally {
    await apiCall(ctl, 'POST', 'simulation/start');
  }
}
const activeVersion = async () => Number((await text(approvals())).match(/Active schedule v(\d+)/)[1]);
const toast = (re) => page.getByRole('region', { name: 'Notifications' }).getByText(re).first();

// 0. deterministic start: a fresh synthetic day, running
const admin = await apiLogin('radtech');
const reset = await apiCall(admin, 'POST', 'simulation/reset', { scenario: 'normal', running: true });
ok(reset.status === 200, `server reset to the "normal" scenario (${reset.status})`);

await page.goto(BASE, { waitUntil: 'domcontentloaded' });

await step(page, 'sign-in', async () => {
  const dlg = page.getByRole('dialog', { name: /Sign in to Smart CT Flow/ });
  await dlg.waitFor({ timeout: 10000 });
  ok(true, 'sign-in dialog shown (server reachable)');
  await dlg.getByLabel('Username').fill('radtech');
  await dlg.getByLabel('Password').fill('wrong-password');
  await dlg.getByRole('button', { name: 'Sign in' }).click();
  await dlg.getByRole('alert').waitFor({ timeout: 5000 });
  ok(/Invalid username or password/.test(await text(dlg.getByRole('alert'))), 'wrong password shows an error');
});

let proposal = null;
await step(page, 'er-staff-proposes', async () => {
  await login('er.staff');
  await page.getByText('Live', { exact: true }).waitFor({ timeout: 10000 });
  ok(true, 'WebSocket authenticated → Live indicator');
  ok(/approved schedule v\d+/.test(await text(live)), 'live view shows the server schedule version');
  await live.getByRole('button', { name: 'Register emergency' }).click();
  const em = page.getByRole('dialog').filter({ hasText: 'Register Emergency' });
  await em.getByText('AI recommended').waitFor({ timeout: 30000 });
  const emt = await text(em);
  ok(/Door-to-CT estimate/.test(emt) && /Affected queued patients/.test(emt) && /Why CT-\d\?/.test(emt), 'routing preview shows door-to-CT, affected patients and rationale');
  await em.getByRole('button', { name: 'Propose Re-Route' }).click();
  const prop = page.getByRole('dialog').filter({ hasText: 'authorize routing' });
  await prop.waitFor({ timeout: 30000 });
  const pt = await text(prop);
  ok(/awaiting authorization/.test(pt) && (await prop.getByRole('button', { name: 'Approve & Commit' }).isDisabled()), 'ER staff can propose but not approve');
  proposal = { code: pt.match(/(ER-\d+) — authorize/)[1], v: pt.match(/proposal v(\d+)/)[1] };
  await prop.getByRole('button', { name: 'Close', exact: true }).click();
  await logout();
});

await step(page, 'radiologist-approves-and-sets-priority', async () => {
  await login('radiologist');
  const v0 = await activeVersion();
  const row = approvals().locator('li').filter({ hasText: new RegExp(`v${proposal.v}\\s*${proposal.code}`) }).first();
  ok(await row.getByRole('button', { name: 'Approve' }).isDisabled(), 'Approve is disabled until Review is opened');
  await row.getByRole('button', { name: 'Review' }).click();
  await row.getByText(/later \(avg/).waitFor({ timeout: 8000 });
  await row.getByRole('button', { name: 'Approve' }).click();
  // The simulation keeps running: if a queued patient started elsewhere after the proposal, the server refuses the
  // stale approval and the row offers a re-preview on the current queue — the designed recovery path.
  const first = await Promise.race([
    toast(/Schedule v\d+ approved/).waitFor({ timeout: 15000 }).then(() => 'approved'),
    row.getByRole('button', { name: 'Re-preview on current queue' }).waitFor({ timeout: 15000 }).then(() => 'stale'),
  ]);
  if (first === 'stale') {
    info('approval refused as stale (a patient started after the preview) → re-preview and approve again');
    await row.getByRole('button', { name: 'Re-preview on current queue' }).click();
    const fresh = approvals().locator('li').filter({ hasText: proposal.code }).first();
    await fresh.getByRole('button', { name: 'Review' }).waitFor({ timeout: 30000 });
    await fresh.getByRole('button', { name: 'Review' }).click();
    await fresh.getByRole('button', { name: 'Approve' }).click();
    await toast(/Schedule v\d+ approved/).waitFor({ timeout: 15000 });
  }
  await page.waitForTimeout(1500);
  ok((await activeVersion()) > v0, `radiologist approval committed a new version (v${v0} → v${await activeVersion()})`);
  // clinical priority on the first routine/urgent patient waiting for CT-1
  const btn = live.getByRole('button', { name: /^(Urgent|Routine) — Set priority for / }).first();
  const label = await btn.getAttribute('aria-label');
  const wasRoutine = /^Routine/.test(label);
  await btn.click();
  const form = btn.locator('xpath=following-sibling::form[1]');
  await form.getByLabel('Priority').selectOption(wasRoutine ? '2' : '3');
  await form.getByLabel(/Reason/).fill('E2E: synthetic clinical re-triage');
  await form.getByRole('button', { name: 'Save priority' }).click();
  await toast(/priority (Routine|Urgent|Critical) → (Routine|Urgent|Critical)/).waitFor({ timeout: 10000 });
  ok(true, `radiologist changed clinical priority (${label.match(/for (\S+)/)[1]} ${wasRoutine ? 'Routine → Urgent' : 'Urgent → Routine'})`);
  await logout();
});

await step(page, 'radtech-emergency-commit', async () => {
  await login('radtech');
  const clk0 = await text(page.locator('header span.num').first());
  await page.waitForTimeout(2500);
  ok(clk0 !== (await text(page.locator('header span.num').first())), 'server clock advancing in the header');
  await withClockPaused(async () => {
    await live.getByRole('button', { name: 'Register emergency' }).click();
    const em = page.getByRole('dialog').filter({ hasText: 'Register Emergency' });
    await em.getByRole('radio', { name: /Trauma/ }).click();
    await em.getByText('AI recommended').waitFor({ timeout: 30000 });
    await em.getByRole('button', { name: 'Propose Re-Route' }).click();
    const prop = page.getByRole('dialog').filter({ hasText: 'authorize routing' });
    await prop.waitFor({ timeout: 30000 });
    await prop.getByRole('button', { name: 'Approve & Commit' }).click();
    await toast(/Trauma routed to CT-\d/).waitFor({ timeout: 15000 });
  });
  ok((await page.getByRole('dialog').filter({ hasText: 'authorize routing' }).count()) === 0, 'radtech approve & commit → routed, modal closed');
});

await step(page, 'prealert-hold-readiness-standdown', async () => {
  await withClockPaused(async () => {
    await live.getByRole('button', { name: 'Register emergency' }).click();
    const em = page.getByRole('dialog').filter({ hasText: 'Register Emergency' });
    await em.getByRole('radio', { name: /Code Stroke/ }).click();
    await em.getByRole('radio', { name: /Pre-alert \(on the way\)/ }).click();
    await em.getByRole('radio', { name: '20 min' }).click();
    await em.getByText('AI recommended').waitFor({ timeout: 30000 });
    await em.getByRole('button', { name: 'Propose Re-Route' }).click();
    const prop = page.getByRole('dialog').filter({ hasText: 'authorize routing' });
    await prop.waitFor({ timeout: 30000 });
    ok(/arriving ~\d\d:\d\d/.test(await text(prop)) && /IV line\s*Pending/.test(await text(prop)), 'pre-alert proposal shows the expected arrival and the open readiness items');
    await prop.getByRole('button', { name: 'Approve & Commit' }).click();
    await toast(/held for arrival ~\d\d:\d\d/).waitFor({ timeout: 15000 });
  });
  const board = section(page, live, 'Emergency board');
  const row = board.locator('li').filter({ hasText: 'Pre-alert · ambulance' }).filter({ hasText: 'room held' }).first();
  await row.waitFor({ timeout: 15000 });
  ok(/ETA \d\d:\d\d · in \d+ min/.test(await text(row)), 'board shows the held room with the ETA countdown');
  await row.getByRole('button', { name: 'Report IV line done' }).click();
  await toast(/IV line reported done/).waitFor({ timeout: 15000 });
  await row.getByText(/IV line\s*Done/).waitFor({ timeout: 15000 });
  ok(true, 'IV line reported done before arrival');
  await page.screenshot({ path: `${OUT}/backend-emergency-board.png`, fullPage: false });
  await row.getByRole('button', { name: 'Stand down' }).click();
  await row.getByLabel(/Reason for standing down/).fill('E2E: diverted to the stroke centre (synthetic)');
  await row.getByRole('button', { name: 'Stand down' }).click();
  await toast(/stood down — the room is no longer held/).waitFor({ timeout: 15000 });
  ok(true, 'pre-alert stood down → room released');
});

await step(page, 'machine-downtime', async () => {
  const card = live.getByRole('region', { name: 'CT-1 status' });
  await card.getByRole('button', { name: 'Report downtime for CT-1' }).click();
  await card.getByLabel('Reason').fill('E2E: injector fault (synthetic)');
  await card.getByLabel('Expected duration').selectOption('30');
  await card.getByRole('button', { name: 'Mark CT-1 down' }).click();
  await toast(/CT-1 marked down/).waitFor({ timeout: 30000 });
  await card.getByText(/Out of service/).waitFor({ timeout: 10000 });
  ok(true, 'CT-1 reported down → card shows Out of service');
  const row = approvals().locator('li').filter({ hasText: 'downtime' }).first();
  await row.waitFor({ timeout: 15000 });
  const v0 = await activeVersion();
  await row.getByRole('button', { name: 'Review' }).click();
  await row.getByText(/later \(avg/).waitFor({ timeout: 8000 });
  await row.getByRole('button', { name: 'Approve' }).click();
  await toast(/Schedule v\d+ approved/).waitFor({ timeout: 15000 });
  await page.waitForTimeout(1500);
  ok((await activeVersion()) > v0, 'downtime re-plan approved as a new version');
  await card.getByRole('button', { name: 'Mark CT-1 available' }).click();
  await toast(/CT-1 back in service/).waitFor({ timeout: 30000 });
  ok(true, 'CT-1 brought back into service');
});

await step(page, 'version-history-rollback', async () => {
  const panel = approvals();
  await panel.getByRole('button', { name: /Version history/ }).click();
  const list = panel.getByRole('list', { name: 'Schedule version history' });
  await list.getByText('active', { exact: true }).waitFor({ timeout: 10000 });
  const restore = list.getByRole('button', { name: /Restore v\d+/ }).first();
  const target = (await restore.getAttribute('aria-label')).match(/v(\d+)/)[1];
  const v0 = await activeVersion();
  await restore.click();
  await list.getByLabel(/Reason/).fill('E2E: restore the pre-downtime sequence');
  await list.getByRole('button', { name: 'Confirm restore' }).click();
  const outcome = await Promise.race([
    toast(new RegExp(`v${target} restored as v\\d+`)).waitFor({ timeout: 30000 }).then(() => 'restored'),
    list.getByText(/rollback would|no longer valid|only previously active/).waitFor({ timeout: 30000 }).then(() => 'refused'),
  ]);
  if (outcome === 'restored') {
    await page.waitForTimeout(1500);
    ok((await activeVersion()) > v0, `rollback restored v${target} as a new active version`);
  } else {
    ok(true, `rollback of v${target} refused by the server with an explanation (safety rule)`);
    info(await text(list.getByText(/rollback would|no longer valid|only previously active/)));
  }
  await panel.getByRole('button', { name: /Version history/ }).click();
});

await step(page, 'notifications', async () => {
  await page.getByRole('button', { name: /Notifications, (\d+|99\+) unread/ }).click();
  const nd = page.getByRole('dialog', { name: 'Notifications' });
  await nd.waitFor();
  await page.waitForTimeout(800);
  ok((await nd.locator('li').count()) > 0, 'notification list populated');
  await nd.getByRole('button', { name: 'Mark all read' }).click().catch(() => {});
  await page.waitForTimeout(800);
  ok(/Notifications, 0 unread/.test(await page.getByRole('button', { name: /Notifications, (\d+|99\+) unread/ }).getAttribute('aria-label')), 'mark all read → 0 unread');
  await page.keyboard.press('Escape');
  await page.screenshot({ path: `${OUT}/backend-live.png`, fullPage: true });
});

await step(page, 'shadow-mode', async () => {
  await page.getByRole('tab', { name: /Digital Twin/ }).click();
  const tw = page.locator('#panel-twin');
  await tw.getByText(/cohort fingerprint/).waitFor({ timeout: 20000 });
  ok(/Traditional/.test(await text(section(page, tw, 'Server validation'))), 'twin shows the server DES traditional vs smart');
  const card = section(page, tw, 'Shadow Mode');
  const before = (await apiCall(admin, 'GET', 'scheduler/plans/active')).body.version;
  await card.getByRole('radio', { name: 'Patient-first' }).click();
  await card.getByRole('button', { name: /Run shadow/ }).click();
  await card.getByRole('table').getByText('Current schedule').waitFor({ timeout: 60000 });
  const after = (await apiCall(admin, 'GET', 'scheduler/plans/active')).body.version;
  ok(/Not committed/.test(await text(card)) && before === after, `live shadow plan compared; active schedule unchanged (v${before} → v${after})`);
  await card.getByRole('radio', { name: 'Full-day replay' }).click();
  await card.getByRole('button', { name: /Run shadow/ }).click();
  await card.getByRole('table').getByText('Traditional').waitFor({ timeout: 60000 });
  ok(/fingerprint [0-9A-F]+/.test(await text(card)), 'full-day replay compares traditional vs smart on the same cohort');
  await page.screenshot({ path: `${OUT}/backend-twin-shadow.png`, fullPage: true });
});

await step(page, 'benefit-study', async () => {
  const card = section(page, page.locator('#panel-twin'), 'Measured benefit across');
  const tile = card.getByRole('group', { name: 'Emergency door-to-CT' });
  await tile.waitFor({ timeout: 20000 });
  const t = await text(tile);
  ok(/95% CI −[\d.]+ to −[\d.]+ · better on \d+% of 200 days/.test(t), `benefit study: door-to-CT with its 95% interval (${t.trim()})`);
  await card.getByRole('radio', { name: 'CT down' }).click();
  ok(/Duration P80 \d+% · target 80%/.test(await text(card.getByRole('list', { name: 'How often predictions held' }))), 'prediction coverage shown against its targets');
  await card.screenshot({ path: `${OUT}/backend-benefit-study.png` });
  await card.getByRole('button', { name: /Re-run on 50 new days/ }).click();
  await card.getByText(/Fresh run · seeds \d+–\d+ · 50 days/).waitFor({ timeout: 90000 });
  ok(/95% CI/.test(await text(card.getByRole('group', { name: 'Emergency door-to-CT' }))), 'benefit study re-runs live on fresh seeds');
  await card.getByRole('button', { name: /Show the stored 200-day study/ }).click();
});

await step(page, 'predictor', async () => {
  await page.getByRole('tab', { name: /AI Predictor/ }).click();
  const pr = page.locator('#panel-predictor');
  const card = pr.getByText('Room-time prediction (server)').locator('xpath=ancestor::section[1]');
  await card.getByText('p90', { exact: true }).waitFor({ timeout: 10000 });
  const p0 = await text(card);
  await card.getByRole('radio', { name: 'CTA' }).click();
  await card.getByRole('radio', { name: 'ICU bed' }).click();
  await page.waitForTimeout(1200);
  const p1 = await text(card);
  ok(p0 !== p1 && /scan \(cta/.test(p1), 'server duration prediction responds to inputs');
  await pr.getByText(/expected in the next 12 h/).waitFor({ timeout: 10000 });
  await pr.getByText('P90 coverage').waitFor({ timeout: 10000 });
  ok(true, 'process mining, emergency forecast and accuracy panels loaded');
  // Fit to your hospital: the radiographer may change a room's facts, not the department's hours or targets.
  const dept = pr.locator('[aria-label="Department settings"]');
  await dept.getByText(/Version /).waitFor({ timeout: 10000 });
  ok(await dept.getByLabel('Opens').isDisabled(), 'department hours are read-only for the radiographer');
  const ct2 = pr.locator('[aria-label="Room settings"]').getByRole('group', { name: 'CT-2' });
  const before = await ct2.getByLabel('ED to room (min)').inputValue();
  await ct2.getByLabel('ED to room (min)').fill(String(Number(before) + 1));
  await ct2.getByRole('button', { name: 'Save CT-2' }).click();
  await toast(/CT-2 settings saved/).waitFor({ timeout: 10000 });
  await page.waitForTimeout(500);
  ok((await ct2.getByLabel('ED to room (min)').inputValue()) === String(Number(before) + 1), 'room setting saved and reloaded with its new version');
  await pr.locator('[aria-label="Room settings"]').screenshot({ path: `${OUT}/backend-room-settings.png` });
  await ct2.getByLabel('ED to room (min)').fill(before);
  await ct2.getByRole('button', { name: 'Save CT-2' }).click();
  await page.waitForTimeout(1000);
  ok((await ct2.getByLabel('ED to room (min)').inputValue()) === before, 'room setting restored');
  const imp = pr.locator('[aria-label="Tune predictions with your own room times"]');
  await imp.getByRole('button', { name: 'Use the synthetic example' }).click();
  const check = imp.getByRole('table', { name: 'Check on the later 30% of the data' });
  await check.waitFor({ timeout: 60000 });
  info((await text(check)).slice(0, 160));
  ok((await imp.getByRole('button', { name: 'Apply to predictions' }).count()) === 0, 'import checked on later data; applying needs ai:train (not the radiographer)');
  await page.getByRole('tab', { name: /Live Orchestrator/ }).click();
  await logout();
});

await step(page, 'add-and-remove-a-room', async () => {
  // Paused, so idle-room assist cannot start a patient in the new room before it is removed again.
  const ctl = await apiLogin('radtech');
  ok((await apiCall(ctl, 'POST', 'simulation/pause')).status === 200, 'simulation paused while a room is added and removed');
  try {
    await login('radiologist');
    await page.getByRole('tab', { name: /AI Predictor/ }).click();
    const pr = page.locator('#panel-predictor');
    const form = pr.getByRole('group', { name: 'Add a CT room' });
    await form.getByLabel('Room id').fill('CT-3');
    await form.getByLabel('Name').fill('CT-3 Complex (browser check)');
    await form.getByLabel('Scanner AE title (DICOM)').fill('CT3');
    await form.getByRole('radio', { name: 'Complex (like CT-2)' }).click();
    await form.getByRole('button', { name: 'Add room' }).click();
    await toast(/CT-3 added/).waitFor({ timeout: 10000 });
    const ct3 = pr.locator('[aria-label="Room settings"]').getByRole('group', { name: 'CT-3' });
    await ct3.waitFor({ timeout: 10000 });
    ok(true, 'CT-3 added from the form and listed with the rooms');
    await page.getByRole('tab', { name: /Live Orchestrator/ }).click();
    await live.getByText('CT-3', { exact: true }).first().waitFor({ timeout: 10000 });
    ok(true, 'CT-3 shown in the live view');
    await page.getByRole('tab', { name: /AI Predictor/ }).click();
    await ct3.getByRole('button', { name: 'Remove CT-3' }).click();
    await ct3.waitFor({ state: 'detached', timeout: 10000 });
    const rooms = (await apiCall(ctl, 'GET', 'machines')).body.map((m) => m.id).sort().join(',');
    ok(rooms === 'CT-1,CT-2', `unused CT-3 removed from the form (rooms: ${rooms})`);
    await page.getByRole('tab', { name: /Live Orchestrator/ }).click();
    await logout();
  } finally {
    const left = (await apiCall(ctl, 'GET', 'machines')).body.some((m) => m.id === 'CT-3');
    if (left) {
      const r = await apiCall(await apiLogin('radiologist'), 'DELETE', 'machines/CT-3');
      info(`cleanup: CT-3 was left behind, DELETE → ${r.status}`);
    }
    await apiCall(ctl, 'POST', 'simulation/start');
  }
});

await step(page, 'transfer-workflow', async () => {
  await login('coordinator.a');
  ok((await live.getByText('Queue · approved schedule').count()) === 0, 'coordinator A does not see Hospital B CT queue (PDPA)');
  const panel = section(page, live, 'Inter-Hospital Transfers');
  await panel.getByRole('button', { name: 'New referral' }).click();
  const dlg = page.getByRole('dialog').filter({ hasText: 'New inter-hospital referral' });
  await dlg.getByRole('option', { name: /Hospital A/ }).waitFor({ state: 'attached', timeout: 10000 });
  await dlg.getByLabel('Protocol').selectOption('cta');
  await dlg.getByLabel(/Clinical summary/).fill('E2E synthetic referral');
  await dlg.getByRole('button', { name: 'Send referral' }).click();
  const sent = toast(/TR-\d+ referral sent/);
  await sent.waitFor({ timeout: 30000 });
  const code = (await sent.innerText()).match(/TR-\d+/)[0];
  ok(true, `coordinator A sent referral ${code}`);
  await logout();
  await login('coordinator.b');
  const chip = section(page, live, 'Inter-Hospital Transfers').getByRole('tab', { name: new RegExp(code) });
  await chip.click();
  const p = section(page, live, 'Inter-Hospital Transfers');
  await p.getByRole('button', { name: 'Accept transfer' }).click();
  await p.getByLabel(/Deciding physician/).fill('Dr. Somchai (Neurology)');
  await p.getByRole('button', { name: 'Confirm acceptance' }).click();
  await toast(new RegExp(`${code} accepted`)).waitFor({ timeout: 30000 });
  await p.getByText(/Accepted by Dr\. Somchai/).waitFor({ timeout: 10000 });
  await p.getByRole('button', { name: 'Update ETA' }).click();
  await p.getByLabel('Arriving in (min)').fill('35');
  await p.getByRole('button', { name: 'Save ETA' }).click();
  await toast(new RegExp(`${code} ETA updated`)).waitFor({ timeout: 15000 });
  await p.getByRole('button', { name: 'Patient ready' }).click();
  await toast(new RegExp(`${code}: patient ready`)).waitFor({ timeout: 15000 });
  await p.getByRole('button', { name: 'Ambulance departed' }).click();
  await toast(new RegExp(`${code}: ambulance departed`)).waitFor({ timeout: 15000 });
  await p.getByRole('button', { name: 'Mark arrived' }).click();
  await toast(new RegExp(`${code}: arrived at receiving hospital`)).waitFor({ timeout: 15000 });
  ok(true, `coordinator B accepted ${code} with named physician, updated ETA, marked ready, departed and manually arrived`);
});

// Referral handshake (Stage 1): message out, pasted reply in (only ticked items saved, as reported by LINE), arrival,
// the nurse checks against the original (one item differs), the radiologist acknowledges, and the measures count it.
// The clock is paused so the arrived patient is not scanned (and leaves the list) mid-step.
await step(page, 'referral-message-reply-check', async () => {
  await withClockPaused(async () => {
    const a = await apiLogin('coordinator.a');
    const b = await apiLogin('coordinator.b');
    const made = await apiCall(a, 'POST', 'transfers', { referring_code: 'HOSP-A', protocol: 'cta', contrast: true, urgency: 'urgent' });
    ok(made.status === 201, `referral created by API (${made.status})`);
    const { id, code } = made.body;
    const acc = await apiCall(b, 'POST', `transfers/${id}/accept`, { accepting_physician: 'Dr. E2E (synthetic)' });
    ok(acc.status === 200, `referral ${code} accepted by API (${acc.status})`);

    await login('coordinator.b');
    const p = section(page, live, 'Inter-Hospital Transfers');
    await p.getByRole('tab', { name: new RegExp(code) }).click();
    await p.getByRole('button', { name: 'Send what we need' }).click();
    const send = page.getByRole('dialog').filter({ hasText: 'Message to the referring hospital' });
    const box = send.getByLabel('Message');
    await page.waitForFunction((el) => el.value.length > 0, await box.elementHandle(), { timeout: 15000 });
    const msg = await box.inputValue();
    ok(msg.includes(code) && msg.includes('eGFR') && !/SYN-/.test(msg), 'message names the referral code (no patient identity) and asks for eGFR');
    await send.getByLabel('Sent by').selectOption('line');
    await send.getByRole('button', { name: 'Mark as sent' }).click();
    await toast(new RegExp(`Message for ${code} recorded as sent`)).waitFor({ timeout: 15000 });

    await p.getByRole('button', { name: 'Paste reply' }).click();
    const paste = page.getByRole('dialog').filter({ hasText: 'Paste the reply from the referring hospital' });
    const reply = [code, 'ออกจาก รพ. เวลา: __:__', 'เคยแพ้/มีปฏิกิริยาต่อสารทึบรังสี: ไม่มี', 'โรคไต / ฟอกไต / ไตวายเฉียบพลัน: ไม่ทราบ',
      'eGFR: 58  วันที่ตรวจ: 15 ธ.ค.', 'IV: เบอร์ 20 ตำแหน่ง แขนซ้าย', 'น้ำหนัก: 72 กก.', 'CT ที่ทำแล้ว: ไม่มี'].join('\n');
    await paste.getByLabel('Reply text').fill(reply);
    await paste.getByRole('button', { name: 'Read reply' }).click();
    const useIv = paste.getByRole('checkbox', { name: 'Use IV line' });
    await useIv.waitFor({ timeout: 15000 });
    ok(await paste.getByRole('checkbox', { name: 'Use Left the referring hospital' }).isDisabled(), 'an unread departure time cannot be ticked');
    await useIv.uncheck();
    await paste.getByRole('button', { name: 'Confirm and save' }).click();
    await toast(new RegExp(`Reply for ${code} saved \\(5 items\\)`)).waitFor({ timeout: 15000 });
    ok(true, `coordinator B sent the message by LINE and saved 5 of 6 read items for ${code}`);

    const arr = await apiCall(b, 'POST', `transfers/${id}/arrived`, {});
    ok(arr.status === 200, `referral ${code} arrived (${arr.status})`);
    await logout();

    await login('nurse');
    await section(page, live, 'Inter-Hospital Transfers').getByRole('tab', { name: new RegExp(code) }).click();
    await live.getByRole('button', { name: `Open case ${code}` }).click();
    const card = page.getByRole('dialog').filter({ hasText: `Patient ${code}` });
    await card.getByRole('button', { name: 'Matches original — Previous contrast reaction' }).click();
    await card.getByRole('button', { name: 'Differs — Weight' }).click();
    await card.getByLabel('Weight (kg)').fill('80');
    await card.getByRole('button', { name: 'Save' }).click();
    await card.getByText('Differs from original').waitFor({ timeout: 15000 });
    await card.getByText('Checked against original').first().waitFor({ timeout: 15000 });
    const ivRow = card.getByRole('group', { name: 'IV line' });
    ok(/Not known/.test(await ivRow.innerText()), 'the unticked IV line stays Not known');
    ok((await card.getByRole('button', { name: /^Acknowledge — / }).count()) === 0, 'the nurse cannot acknowledge');
    await card.getByRole('button', { name: 'Close dialog' }).click();
    await logout();

    await login('radiologist');
    await section(page, live, 'Inter-Hospital Transfers').getByRole('tab', { name: new RegExp(code) }).click();
    await live.getByRole('button', { name: `Open case ${code}` }).click();
    const rcard = page.getByRole('dialog').filter({ hasText: `Patient ${code}` });
    await rcard.getByRole('button', { name: 'Acknowledge — Weight' }).click();
    await rcard.getByText(/acknowledged by/).first().waitFor({ timeout: 15000 });
    ok(true, `nurse checked ${code} against the original (weight differed); radiologist acknowledged`);
    await rcard.getByRole('button', { name: 'Close dialog' }).click();

    await live.getByText('Referral measures', { exact: true }).click();
    const differed = live.getByText(/Reported, then differed from the original: \d+/);
    await differed.waitFor({ timeout: 15000 });
    const n = Number((await differed.innerText()).match(/: (\d+)/)[1]);
    ok(n >= 1, `referral measures count the difference (${n})`);
  });
});

if (process.env.E2E_STOP_CMD && process.env.E2E_START_CMD) {
  await step(page, 'reconnect', async () => {
    execSync(process.env.E2E_STOP_CMD, { stdio: 'ignore' });
    await page.getByText(/Reconnecting|Polling/).first().waitFor({ timeout: 20000 });
    await page.getByText(/Server unreachable|Real-time channel/).first().waitFor({ timeout: 20000 });
    ok(true, 'server stopped → Reconnecting and degraded banner with last-known data');
    execSync(process.env.E2E_START_CMD, { stdio: 'ignore' });
    const t0 = Date.now();
    await page.getByText('Live', { exact: true }).waitFor({ timeout: 90000 });
    ok(true, `server back → WebSocket Live again after ${((Date.now() - t0) / 1000).toFixed(1)} s`);
  });
} else info('SKIP reconnect check (set E2E_STOP_CMD and E2E_START_CMD to run it)');

await step(page, 'offline-demo-fallback', async () => {
  await logout();
  await page.getByRole('dialog', { name: /Sign in/ }).getByRole('button', { name: 'Continue with offline demo' }).click();
  await live.getByText('Inter-Hospital Transfer ETA').waitFor({ timeout: 8000 });
  ok((await page.getByText('Server available · connect').count()) === 1, 'offline demo renders and offers to reconnect');
});

await finish(browser, errors, [/status of 401/, /status of 409/, /status of 502/, /WebSocket connection to/, /ERR_CONNECTION_REFUSED/]);
