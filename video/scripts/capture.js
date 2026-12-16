// Re-take the shop screens used in the video (public/*.png).
// Start the shop first with sample data, e.g. in Git Bash from the repo root:
//   STORE_DB=/tmp/video-store.db PAYMENTS_DEMO=1 PORT=5080 .venv/Scripts/python app.py
// Then, from video/:  node scripts/capture.js   (needs Playwright installed: npm i -D playwright)
const path = require("path");
const { chromium } = require("playwright");
const B = process.env.SHOP_URL || "http://127.0.0.1:5080";
const out = (n) => path.join(__dirname, "..", "public", n + ".png");
(async () => {
  const b = await chromium.launch();
  const p = await (await b.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2, reducedMotion: "reduce" })).newPage();
  const shot = async (n) => { await p.waitForTimeout(600); await p.screenshot({ path: out(n) }); };
  await p.goto(B + "/"); await shot("home");
  await p.goto(B + "/shop"); await shot("shop");
  await p.goto(B + "/item/SSC-0005"); await shot("item");
  await p.goto(B + "/item/SSC-0001"); await p.click('[data-add-to-cart="SSC-0001"]'); await p.waitForTimeout(500);
  await p.goto(B + "/checkout"); await p.evaluate(() => window.scrollTo(0, 450)); await shot("checkout2");
  await b.close();
})();
