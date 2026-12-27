// Optional offline smoke check for the generated fixture report.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || "playwright");
const browser = await chromium.launch();
try {
  const page = await browser.newPage({offline: true});
  const errors = [];
  page.on("pageerror", err => errors.push(String(err)));
  page.on("request", request => {
    if (!request.url().startsWith("file:")) errors.push("external request");
  });
  await page.goto(pathToFileURL(process.argv[2] || "exports/tcg-demo.html").href);
  const count = () => page.locator("#rows tr").count();
  const initial = await count();
  assert.ok(initial >= 13);
  assert.match(await page.locator("#rows tr:first-child").innerText(), /Signal Beacon/);
  await page.selectOption("#group","1");
  assert.match(await page.innerText("#story"),/4 eligible/);
  await page.selectOption("#sort","rate");
  await page.fill("#search","signal beacon");
  assert.equal(await count(),1);
  await page.fill("#search","no results");
  assert.equal(await count(),0);
  await page.click("#reset");
  assert.equal(await count(),initial);
  await page.setViewportSize({width: 375, height: 810});
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  assert.deepEqual(errors,[]);
  console.log("Offline fixture demo passed. No network requests.");
} finally {
  await browser.close();
}
