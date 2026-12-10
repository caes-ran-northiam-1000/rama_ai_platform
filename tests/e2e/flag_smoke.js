const { chromium } = require("playwright");
(async () => {
  const browser = await chromium.launch({ channel: "chrome" });
  const page = await browser.newPage();
  const errs = [];
  page.on("pageerror", e => errs.push(String(e)));
  await page.goto("http://127.0.0.1:8767/", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(2500);
  // exercise flag-gated surfaces as guest (flags off server-side -> graceful)
  const mic = await page.$("#micButton:not(.hidden)");
  const concepts = await page.$("#wsConceptsLoad");
  console.log("FLAG_SMOKE micVisible:", !!mic, "conceptsBtn:", !!concepts, "jsErrors:", errs.length);
  errs.slice(0,5).forEach(e=>console.log("  ERR:", e.slice(0,120)));
  await browser.close();
})();
