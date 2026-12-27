// Optional browser regression. Run with Playwright and its Chromium installed locally.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || "playwright");
const base = new URL(process.argv[2] || "http://127.0.0.1:8000");
assert.equal(base.hostname, "127.0.0.1");
const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH});
try {
  const page = await browser.newPage({ viewport: {width: 1440, height: 1100} });
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on("pageerror", error => errors.push(String(error)));
  await page.route("**/*", route => new URL(route.request().url()).origin === base.origin
    ? route.continue() : route.abort());
  const wait = async () => page.locator("#table-wrap:not([hidden]) tbody tr").first().waitFor();
  const clickView = async name => {
    await page.locator('[data-view="' + name + '"]').click();
    await wait();
  };
  await page.goto(new URL("/explorer",base).href);
  await wait();
  const read = selector => page.locator(selector).innerText();
  assert.equal(await read("#mode"), "DEMO / SYNTHETIC");
  assert.equal(await read("#valid-decks"), "12");
  assert.equal(await page.locator("#mapping .bar-row").count(), 3);
  assert.match(await read("#table"), /Signal Beacon/);
  if (process.argv[3]) await page.screenshot({path:process.argv[3]});
  const search = page.locator('input[type=search]');
  await search.fill("signal");
  await search.press("Enter");
  await page.waitForURL(/name=signal/);
  assert.equal(await page.locator("#table tbody tr").count(), 2);
  assert.match(await page.locator("#csv").getAttribute("href"), /usage.csv.*name=signal/);
  await page.reload();
  await wait();
  assert.equal(await search.inputValue(), "signal");
  await page.locator("#table button").first().click();
  await page.locator("#detail-content canvas").waitFor();
  assert.equal(await read("#detail-title"), "Signal Beacon");
  assert.equal(await page.locator("#detail-content .bar-row").count(), 3);
  await page.keyboard.press("Escape");
  await page.locator("button[type=reset]").click();
  await wait();
  assert.equal(await search.inputValue(), "");
  await page.locator("#mix button").first().click();
  await page.locator("#clear-archetype").waitFor();
  assert.ok(Number(await read("#valid-decks")) < 12);
  await page.locator("#clear-archetype").click();
  await wait();
  assert.equal(await read("#valid-decks"), "12");
  await clickView("rankings");
  assert.match(await read("#table tbody tr:first-child"), /Signal Beacon/);
  await clickView("cards");
  await page.locator("#next").click();
  await wait();
  assert.match(await read("#page-info"), /^16/);
  await clickView("decks");
  await page.locator("#table button").first().click();
  await page.locator("#detail-content tbody tr").first().waitFor();
  await page.keyboard.press("Escape");
  await clickView("events");
  await clickView("history");
  assert.match(await read("#table"), /seed/);
  assert.match(await read("#description"), /Only the format filter/);
  await clickView("usage");
  await page.locator("select[name=format]").selectOption("EXPANDED");
  await page.locator("#filters button[type=submit]").click();
  await page.getByText(/No cards match/).waitFor();
  assert.ok(await page.locator("#csv").isHidden());
  await page.locator("button[type=reset]").click();
  await wait();
  for (const width of [360, 390, 768, 1024, 1280]) {
    await page.setViewportSize({width, height:840});
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "overflow at " + width);
  }
  assert.deepEqual(errors, []);
  console.log("Fixture dashboard passed search, bookmark, CSV link, details, cohort, tabs, paging, empty state and five viewport checks.");
} finally {
  await browser.close();
}
