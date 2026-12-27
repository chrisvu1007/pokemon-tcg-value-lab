import assert from "node:assert/strict";
import {createRequire} from "node:module";
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || "playwright");
const base = new URL(process.argv[2] || "http://127.0.0.1:18165");
assert.equal(base.hostname,"127.0.0.1");
const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH});
try {
  const page = await browser.newPage();
  page.setDefaultTimeout(18000);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  page.on("response", r => { if (r.status() >= 400) console.log(r.status(),r.url()); });
  await page.goto(new URL("/recommend",base).href);
  await page.locator("#search button[type=submit]").click();
  await page.locator("#picks summary").first().click();
  const button = page.locator(".preview-name").first();
  const preview = page.locator("#card-preview");
  await button.hover();
  await preview.locator("canvas").waitFor();
  console.log(await preview.innerText());
  assert.match(await preview.innerText(), /match win rate/);
  const live = await page.locator("#dataset").getAttribute("data-mode") === "live";
  if (live) {
    await preview.locator("img").waitFor();
  }
  await page.keyboard.press("Escape");
  await preview.waitFor({state:"hidden"});
  await page.setViewportSize({width:375,height:760});
  await button.click();
  await preview.locator("canvas").waitFor();
  const rect = await preview.boundingBox();
  assert(rect.x >= 0 && rect.x + rect.width <= 375 && rect.y >= 0 && rect.y + rect.height <= 760);
  await page.setViewportSize({width:1300,height:850});
  await page.goto(new URL("/explorer",base).href);
  await page.locator('[data-view="decks"]').click();
  await page.locator("#table tbody tr:first-child td:first-child button").first().click();
  const target = page.locator("dialog .preview-name").first();
  await target.scrollIntoViewIfNeeded();
  await target.focus();
  await preview.getByText(/match win rate/).waitFor();
  await preview.locator("canvas").waitFor();
  if (live) {
    await preview.locator("img").waitFor();
  }
  console.log(await preview.innerText());
  // Exercise multiple dates in the browser only, without writing to the database.
  await page.route("**/cards/*/prices?*", async route => {
    const response = await route.fetch();
    const json = await response.json();
    const point = json.data.find(p => ["normal","holo"].includes(p.variant));
    const end = Date.parse(json.filters.price_as_of);
    json.data = [0,1,35].map((days,i) => ({
      ...point, amount: String(1 + i), observed_at:new Date(end-days*86400000).toISOString()
    }));
    json.pagination.total = 3;
    await route.fulfill({response,json});
  });
  await page.goto(new URL("/recommend",base).href);
  await page.locator("#search button[type=submit]").click();
  await page.locator("#picks summary").first().click();
  await button.hover();
  await preview.getByText(/3 days observed/).waitFor();
  assert.match(await preview.innerText(), /\$3\.00 → \$1\.00/);
  assert.deepEqual(errors,[]);
} finally { await browser.close(); }
