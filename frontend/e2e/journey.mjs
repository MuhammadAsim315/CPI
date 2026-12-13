// End-to-end browser test of the web portal: signup -> upload -> processing -> new version ->
// users -> library -> mobile -> logout -> failed login. Fails (exit 1) if any step breaks.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { chromium } from "playwright";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
// Usage (backend on :8000 and frontend on :3000 running):  npm run e2e
const out = process.argv[2] ?? path.join(__dirname, "screenshots");
const samples = process.argv[3] ?? path.join(__dirname, "..", "..", "backend", "samples");
fs.mkdirSync(out, { recursive: true });
const W = process.env.E2E_BASE_URL ?? "http://127.0.0.1:3000";
(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1360, height: 900 } });
  const errors = [];
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  page.on("pageerror", (e) => errors.push(String(e)));
  const shot = async (n) => { await page.screenshot({ path: path.join(out, n + ".png"), fullPage: true }); console.log("shot", n, page.url()); };
  const stamp = Date.now() % 100000;

  await page.goto(W); await shot("01-landing");
  await page.goto(W + "/signup"); await shot("02-signup");
  await page.fill("#company_name", `Initech ${stamp}`);
  await page.fill("#name", "Ayesha Siddiqui");
  await page.fill("#email", `ayesha${stamp}@initech.test`);
  await page.fill("#password", "Secure-Policy-2026");
  await page.fill("#confirm", "Secure-Policy-2026");
  await page.click("button[type=submit]");
  await page.waitForURL("**/admin/documents**"); await page.waitForTimeout(800); await shot("03-documents-empty-welcome");

  await page.goto(W + "/admin/documents/upload"); await page.waitForSelector("text=Select all");
  await page.setInputFiles("#file-input", path.join(samples, "leave_policy_v1.pdf"));
  await page.waitForTimeout(300);
  await page.click("text=Select all");
  await page.fill("#effective", "2025-07-01");
  await shot("04-upload-filled");
  await page.click("button:has-text('Upload document')");
  await page.waitForURL("**/admin/documents/*?uploaded=1");
  await page.waitForSelector("text=is indexed and now available", { timeout: 60000 });
  await page.waitForTimeout(500); await shot("05-detail-indexed");
  await page.click("text=Show sections"); await page.waitForSelector("text=tokens"); await shot("06-detail-sections"); await page.evaluate(() => window.scrollTo(0, 0)); await page.screenshot({ path: path.join(out, "06b-viewport.png") });

  // upload v2 from the detail page
  await page.click("button:has-text('Upload new version')");
  await page.setInputFiles("#file-input", path.join(samples, "leave_policy_v2.pdf"));
  await page.fill("#v-note", "Annual leave increased to 25 days");
  await page.click("button:has-text('Upload version 2')");
  await page.waitForSelector("text=Version 2 is indexed", { timeout: 60000 });
  await page.waitForTimeout(500); await shot("07-detail-v2-incremental");

  await page.goto(W + "/admin/documents"); await page.waitForSelector("table"); await shot("08-documents-list");
  await page.goto(W + "/admin/users"); await page.waitForSelector("code"); await page.waitForTimeout(500); await shot("09-users");
  await page.goto(W + "/library"); await page.waitForSelector("text=Leave Policy"); await shot("10-library");
  await page.click("text=Leave Policy"); await page.waitForSelector("article"); await shot("11-policy-viewer");

  const mobile = await browser.newPage({ viewport: { width: 390, height: 844 } });
  await mobile.context().addCookies(await page.context().cookies());
  await mobile.goto(W + "/admin/documents"); await mobile.waitForSelector("table");
  await mobile.screenshot({ path: path.join(out, "12-mobile-documents.png"), fullPage: true }); console.log("shot 12-mobile");

  await page.click("text=Log out"); await page.waitForURL("**/login?loggedout=1"); await shot("13-login-after-logout");
  await page.fill("#email", "nobody@initech.test"); await page.fill("#password", "Wrong-password-1"); await page.click("button[type=submit]");
  await page.waitForSelector("text=Invalid email or password"); await shot("14-login-error");

  console.log("console errors:", JSON.stringify(errors));
  await browser.close();
})().catch((e) => { console.error("FAILED:", e.message); process.exit(1); });
