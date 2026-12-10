const { chromium } = require("playwright");
const fs = require("fs");

(async () => {
  const browser = await chromium.launch({ channel: "chrome" });
  const page = await browser.newPage();
  const errors = [];
  page.on("console", m => { if (m.type() === "error") errors.push(m.text()); });
  page.on("pageerror", e => errors.push(String(e)));
  await page.goto("http://127.0.0.1:8767/", { waitUntil: "domcontentloaded", timeout: 30000 });
  await page.waitForTimeout(2500);
  await page.addScriptTag({ url: "http://127.0.0.1:8767/assets/vendor/axe.min.js" });
  const results = await page.evaluate(async () => {
    return await axe.run(document, { resultTypes: ["violations"] });
  });
  const v = results.violations || [];
  console.log("AXE VIOLATIONS:", v.length);
  console.log("=== AXE VIOLATIONS:", v.length, "===");
  for (const viol of v) {
    console.log(`\n[${viol.impact}] ${viol.id}: ${viol.help}`);
    for (const n of viol.nodes.slice(0, 3)) console.log("   ", n.target.join(" "), "-", (n.failureSummary || "").split("\n")[0]);
  }
  console.log("\n=== CONSOLE ERRORS:", errors.length, "===");
  errors.slice(0, 10).forEach(e => console.log("  ", e.slice(0, 160)));
  await browser.close();
  process.exit(v.length > 0 ? 1 : 0);
})();
