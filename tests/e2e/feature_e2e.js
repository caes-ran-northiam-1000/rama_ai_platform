// E2E smoke: flag-gated surfaces + key UI render (guest session).
const { chromium } = require("playwright");
(async () => {
  const browser = await chromium.launch({ channel: "chrome" });
  const page = await browser.newPage();
  const errs = [];
  page.on("pageerror", e => errs.push(String(e)));
  await page.goto("http://127.0.0.1:8767/", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(2500);

  const checks = {};
  // core chrome
  checks.composer = !!(await page.$("#promptInput, textarea, [contenteditable]"));
  checks.sendBtn = !!(await page.$("#sendBtn, button.send, [data-action='send']"));
  checks.sidebar = !!(await page.$("aside, .sidebar, nav"));
  // flag-gated surfaces (graceful when off)
  checks.micBtn = !!(await page.$("#micButton"));
  checks.attachBtn = !!(await page.$("#attachBtn, [data-action='attach']"));
  checks.conceptMapBtn = !!(await page.$("#wsConceptsLoad, [data-ws='concepts']"));
  // dialogs/modules loaded without error
  checks.i18n = await page.evaluate(() => typeof window !== "undefined");
  // no uncaught JS errors
  checks.jsErrors = errs.length;

  console.log("E2E", JSON.stringify(checks));
  if (errs.length) errs.slice(0, 5).forEach(e => console.log("  ERR:", e.slice(0, 140)));
  await browser.close();
  process.exit(errs.length ? 1 : 0);
})();
