// Shared helpers for the browser end-to-end checks (playwright-core, headless Chromium).
// Env: E2E_BASE (default http://localhost:5173/), E2E_OUT (screenshots, default e2e/.out),
//      CHROMIUM_PATH (optional browser binary; otherwise the playwright-core managed headless shell).
import { mkdirSync } from 'node:fs';
import { chromium } from 'playwright-core';

export const BASE = process.env.E2E_BASE ?? 'http://localhost:5173/';
export const OUT = process.env.E2E_OUT ?? new URL('./.out/', import.meta.url).pathname;
mkdirSync(OUT, { recursive: true });

/** `pageOptions` are passed to newPage (e.g. bypassCSP for a test tool that injects a script). */
export async function startBrowser(pageOptions = {}) {
  const browser = await chromium.launch(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {});
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, ...pageOptions });
  const errors = [];
  page.on('pageerror', (e) => errors.push('pageerror: ' + e.message));
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push('console: ' + m.text().slice(0, 200));
  });
  return { browser, page, errors };
}

let fails = 0;
let passes = 0;
export const ok = (cond, msg) => {
  if (cond) passes++;
  else fails++;
  console.log((cond ? 'PASS ' : 'FAIL ') + msg);
};
export const info = (msg) => console.log('     ' + msg);
export const text = async (loc) => (await loc.innerText()).replace(/\s+/g, ' ');
export const section = (page, scope, title) => scope.getByText(title).first().locator('xpath=ancestor::section[1]');

/** Report unexpected console errors, print the summary and exit non-zero on any failure. */
export async function finish(browser, errors, expected = []) {
  const unexpected = errors.filter((e) => !expected.some((r) => r.test(e)));
  ok(unexpected.length === 0, `no unexpected page errors (${unexpected.length} unexpected, ${errors.length - unexpected.length} expected)`);
  for (const e of [...new Set(unexpected)].slice(0, 10)) console.log('   ', e);
  console.log(fails ? `${fails} FAILED, ${passes} passed` : `ALL PASSED (${passes})`);
  await browser.close();
  process.exit(fails ? 1 : 0);
}

/** Run a step; a thrown error counts as a failure (with a screenshot) instead of aborting the whole run. */
export async function step(page, name, fn) {
  try {
    await fn();
  } catch (e) {
    ok(false, `${name}: ${String(e?.message ?? e).split('\n')[0]}`);
    await page.screenshot({ path: `${OUT}/fail-${name.replace(/\W+/g, '-')}.png`, fullPage: true }).catch(() => {});
  }
}
