const { chromium } = require("playwright");
(async () => {
  const browser = await chromium.launch({ channel: "chrome" });
  const page = await browser.newPage();
  await page.goto("http://127.0.0.1:8767/", { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(2000);
  // inject 100 chats x 500 messages worst case into localStorage
  const chats = {};
  for (let c = 0; c < 100; c++) {
    const msgs = [];
    for (let i = 0; i < 50; i++) msgs.push({ role: i%2?"assistant":"user", text:`chat${c} msg${i} `+"x".repeat(80), createdAt: i });
    chats[`chat_${c}`] = { id:`chat_${c}`, title:`Chat ${c}`, updatedAt: Date.now()-c, messages: msgs };
  }
  try {
  await page.evaluate((chats) => {
    localStorage.setItem("rama_workbench_chats", JSON.stringify(chats));
    localStorage.setItem("rama_workbench_active_chat", "chat_0");
  }, chats);
  } catch(e) { console.log("LS_ERR:", e.message); }
  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForTimeout(3000);
  const metrics = await page.evaluate(() => {
    const items = document.querySelectorAll(".chat-item, .conversation-item, [data-chat-id]").length;
    return { renderedItems: items, lsSize: (localStorage.getItem("rama_workbench_chats")||"").length };
  });
  console.log("BENCH:", JSON.stringify(metrics));
  await browser.close();
})();
