// Offline-demo browser checks (in-browser discrete-event simulation, no backend): the original 14 acceptance
// tests of the frontend spec. Run against a UI whose /health is unreachable, e.g.
//   SMARTCT_API_URL=http://localhost:9 npx vite --port 5174   then   E2E_BASE=http://localhost:5174/ npm run e2e:demo
import { BASE, OUT, finish, ok, startBrowser, text } from './lib.mjs';

const { browser, page, errors } = await startBrowser();
await page.goto(BASE, { waitUntil: 'networkidle' });
await page.getByText('Offline demo').first().waitFor({ timeout: 15000 });
await page.waitForTimeout(800);
const live = page.locator('#panel-live');

// 1. default dataset: 95 patients, 2 CT machines
{
  const progress = await text(live.getByText('Daily Progress').locator('xpath=ancestor::section[1]'));
  ok(/\/ 95\b/.test(progress), `1. default cohort has 95 patients (${(progress.match(/\d+ \/ \d+/) || [])[0]})`);
  ok((await live.getByRole('heading', { name: /^CT-[12]$/ }).count()) === 2, '1. two CT machines shown');
}

// 12. timers & stages progress
const t0 = await text(live.locator('span.num.w-\\[74px\\]'));
const prog0 = await text(live.getByText('Daily Progress').locator('xpath=ancestor::section[1]'));
for (let i = 0; i < 6; i++) await live.getByRole('button', { name: '+5 min' }).click();
await page.waitForTimeout(300);
const t1 = await text(live.locator('span.num.w-\\[74px\\]'));
const prog1 = await text(live.getByText('Daily Progress').locator('xpath=ancestor::section[1]'));
ok(t0 !== t1, `clock advanced ${t0} -> ${t1}`);
ok(prog0 !== prog1, `daily progress changed: "${prog0.slice(0,40)}" -> "${prog1.slice(0,40)}"`);

// 8. ambulance ETA updates (transfer card)
const tr0 = await text(live.getByText('Inter-Hospital Transfer ETA').locator('xpath=ancestor::section[1]'));
await live.getByRole('button', { name: '+5 min' }).click(); await page.waitForTimeout(200);
const tr1 = await text(live.getByText('Inter-Hospital Transfer ETA').locator('xpath=ancestor::section[1]'));
const km = s => (s.match(/([\d.]+) km remaining/) || [])[1];
ok(km(tr0) !== km(tr1), `ambulance moved: ${km(tr0)} km -> ${km(tr1)} km remaining`);
const eta = s => (s.match(/Arrival (\d\d:\d\d)/) || [])[1];
console.log('     ETA readings', eta(tr0), eta(tr1), (tr1.match(/Traffic Delay|En Route|Arriving|Arrived/)||[])[0]);

// 9. emergency injection
await live.getByRole('button', { name: 'Pause' }).click();
await live.getByRole('button', { name: 'Register emergency' }).click();
await page.waitForTimeout(400);
const dlg = page.getByRole('dialog');
ok(await dlg.isVisible(), 'emergency modal opened');
const dtext = await text(dlg);
ok(/AI recommended/.test(dtext) && /Door-to-CT estimate/.test(dtext) && /Affected queued patients/.test(dtext) && /Predicted queue delay/.test(dtext) && /Current scan completes/.test(dtext), 'modal shows recommendation, door-to-CT, affected patients, delay, scan completion');
await page.screenshot({ path: `${OUT}/demo-modal.png` });
await dlg.getByRole('radio', { name: /Trauma/ }).click();
await dlg.getByRole('button', { name: 'Confirm Re-Route (1-Click)' }).click();
await page.waitForTimeout(400);
ok(!(await dlg.isVisible().catch(() => false)), 'modal closed after confirm');
const toastTxt = await text(page.getByRole('region', { name: 'Notifications' }));
ok(/ER-L1 Trauma routed to CT-/.test(toastTxt), `toast: ${toastTxt.slice(0, 120)}`);
await live.getByRole('button', { name: 'Resume' }).click();
await live.getByRole('button', { name: '+5 min' }).click(); await page.waitForTimeout(300);
const logTxt = await text(live.getByText('Operational Event Log').locator('xpath=ancestor::section[1]'));
ok(/ER-L1/.test(logTxt) && /approved route ER-L1/.test(logTxt), 'event log records ER-L1 approval and routing');
await page.screenshot({ path: `${OUT}/demo-live.png`, fullPage: true });
// reset
await live.getByRole('button', { name: 'Reset' }).click(); await page.waitForTimeout(300);
const logAfterReset = await text(live.getByText('Operational Event Log').locator('xpath=ancestor::section[1]'));
ok(!/ER-L1/.test(logAfterReset), 'live reset clears injected emergency');

// Digital twin
await page.click('#tab-twin'); await page.waitForTimeout(700);
const twin = page.locator('#panel-twin');
const kpi = async (label) => text(twin.getByText(label, { exact: true }).locator('xpath=ancestor::section[1]'));
const smartVal = s => (s.match(/B · Smart ([\d./ ]+(min|h|\/day|%)?)/) || [])[1];
const base = { wait: smartVal(await kpi('Average Waiting Time')), ops: smartVal(await kpi('Total Daily Operating Time')) };
const tl = async () => text(twin.getByText('Operating Timeline').locator('xpath=ancestor::section[1]'));
const reroutes = s => (s.match(/Lane re-routes (\d+)/) || [])[1];
const fp = async () => (await text(twin.getByText(/Synthetic cohort #/).locator('xpath=..'))).match(/Fingerprint (\w+)/)[1];
const fp0 = await fp();
console.log('     baseline smart', base, 'reroutes', reroutes(await tl()));
await twin.getByRole('switch').nth(0).click(); await page.waitForTimeout(250); // prep bay off
const noBay = smartVal(await kpi('Total Daily Operating Time'));
ok(noBay !== base.ops, `5. Prep Bay OFF changes operating time ${base.ops} -> ${noBay}`);
await twin.getByRole('switch').nth(0).click(); await page.waitForTimeout(250);
await twin.getByRole('switch').nth(1).click(); await page.waitForTimeout(250); // lane splitting off
await twin.getByRole('radio', { name: 'B · Smart' }).click();
const tlNoSplit = await tl();
const utilTxt = await kpi('CT Utilization (avg)');
ok(reroutes(tlNoSplit) === '0', `6. Lane Splitting OFF -> re-routes ${reroutes(tlNoSplit)}; util card: ${utilTxt.slice(0, 90)}`);
await twin.getByRole('switch').nth(1).click(); await page.waitForTimeout(250);
// The Predictor insight reflects the Twin settings: read it on its own tab (views load on first visit).
const etaInsight = async () => {
  await page.click('#tab-predictor');
  const t = await text(page.locator('#panel-predictor').getByText('Transfer ETA uncertainty').locator('xpath=ancestor::article[1]'));
  await page.click('#tab-twin'); await page.waitForTimeout(150);
  return t;
};
const ins0 = await etaInsight();
await twin.getByRole('switch').nth(2).click(); await page.waitForTimeout(250); // eta sync off
const ins1 = await etaInsight();
const a2ct = s => (s.match(/Arrival-to-CT: (\d+) min traditional vs (\d+) min smart/) || []).slice(1).join('/');
ok(a2ct(ins0) !== a2ct(ins1), `7. ETA Sync OFF changes transfer arrival-to-CT (trad/smart) ${a2ct(ins0)} -> ${a2ct(ins1)}`);
// slider
const slider = twin.locator('input[type=range]').first();
await slider.focus(); for (let i = 0; i < 25; i++) await page.keyboard.press('ArrowRight');
await page.waitForTimeout(300);
const sc = await text(twin.getByText('Scenario A', { exact: true }).locator('xpath=ancestor::section[1]'));
ok(/\/124/.test(sc), `3. slider to 120 patients -> scenario A total ${(sc.match(/\/\d+/)||[])[0]}`);
const fp1 = await fp();
ok(fp0 !== fp1, `cohort fingerprint changed ${fp0} -> ${fp1}`);
ok(/Identical inputs for A & B/.test(await text(twin)), '4. identical inputs badge shown');
// run playback & pause
await twin.getByRole('button', { name: 'Run' }).click(); await page.waitForTimeout(1200);
const st = await text(twin.locator('aside'));
ok(/Running/.test(st), 'twin playback running');
await twin.getByRole('button', { name: 'Pause' }).click();
await page.screenshot({ path: `${OUT}/demo-twin.png` });
// reset
await twin.getByRole('button', { name: 'Reset' }).click(); await page.waitForTimeout(300);
const fp2 = await fp();
ok(fp2 === fp0 && smartVal(await kpi('Average Waiting Time')) === base.wait, `13. reset restores defaults (fp ${fp2}, wait ${smartVal(await kpi('Average Waiting Time'))})`);
// new cohort
await twin.getByRole('button', { name: 'New Cohort' }).click(); await page.waitForTimeout(300);
ok((await fp()) !== fp0, 'new cohort generates a different fingerprint');
await twin.getByRole('button', { name: 'Reset' }).click(); await page.waitForTimeout(200);

// predictor
await page.click('#tab-predictor'); await page.waitForTimeout(300);
const pred = page.locator('#panel-predictor');
const val = async () => (await text(pred.getByText('Predicted room occupancy').locator('xpath=..'))).match(/([\d.]+) min/)[1];
const seen = [await val()];
for (const name of ['CTA', 'Non-Contrast', 'ICU', 'Isolation Room', 'Brain', 'OPD Walk-in', 'IV Contrast']) {
  await pred.getByRole('radio', { name, exact: true }).click(); await page.waitForTimeout(80);
  seen.push(await val());
}
await pred.getByRole('switch').click(); seen.push(await val());
ok(seen.every((v, i) => i === 0 || v !== seen[i - 1]), `10. predictor responds to every input: ${seen.join(' → ')}`);
// process mining filter
const pm = async () => text(pred.getByText('Process Mining').locator('xpath=ancestor::section[1]'));
const p0 = await pm(); await pred.getByRole('radio', { name: /^ICU \d+$/ }).click(); const p1 = await pm();
ok(p0 !== p1 && /7 patients|\d+ patients/.test(p1), 'process mining filter recalculates');
// state preserved across tabs
await pred.getByRole('radio', { name: 'Traditional' }).click();
await page.click('#tab-live'); await page.waitForTimeout(200); await page.click('#tab-predictor'); await page.waitForTimeout(200);
ok(await pred.getByRole('radio', { name: 'Traditional' }).getAttribute('aria-checked') === 'true', '2. UI state preserved across tab switches');

// 14. no runtime errors (TypeScript is checked by `npm run build`); the /health probe of the absent backend is expected
await finish(browser, errors, [/status of 50[0-9]/, /ERR_CONNECTION_REFUSED/, /Failed to load resource/]);
