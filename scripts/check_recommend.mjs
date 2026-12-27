import assert from "node:assert/strict";
import {createRequire} from "node:module";

const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || "playwright");
const base = new URL(process.argv[2] || "http://127.0.0.1:18164");
assert.equal(base.hostname, "127.0.0.1");
const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH});
try {
  const page = await browser.newPage();
  page.setDefaultTimeout(10000);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*", route => {
    const r = route.request();
    return r.method() === "GET" && new URL(r.url()).origin === base.origin
      ? route.continue() : route.abort();
  });
  await page.goto(new URL("/recommend",base).href);
  await page.getByText("Synthetic demo", {exact:false}).waitFor();
  assert.equal(await page.locator("#picks article").count(),0);
  await page.getByText("Find decks", {exact:true}).click();
  await page.getByText("Efficient pick", {exact:true}).waitFor();
  await page.locator("#picks summary").first().click();
  const downloaded = page.waitForEvent("download");
  await page.getByText("Download list (.txt)").first().click();
  const file = await downloaded;
  let count = 0;
  for await (const chunk of await file.createReadStream()) {
    for (const match of chunk.toString().matchAll(/^(\d+) /gm)) count += Number(match[1]);
  }
  assert.equal(count, 60);
  await page.locator("[name=budget]").fill("1");
  await page.getByText("Find decks", {exact:true}).click();
  await page.getByText("Explore by placement").click();
  await page.locator("#picks article").nth(2).waitFor();
  await page.setViewportSize({width:375,height:800});
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.locator("[name=pokemon]").selectOption("Circuit Owl");
  await page.getByText("Find decks", {exact:true}).click();
  await page.locator("#picks article").nth(2).waitFor();
  for (const deck of await page.locator("#picks article").all()) {
    assert.match(await deck.textContent(), /Circuit Owl/);
  }
  await page.getByText("Reset", {exact:true}).click();
  await page.getByText(/Choose your filters/).waitFor();
  assert.equal(await page.locator("#picks article").count(),0);
  assert.deepEqual(errors, []);
  console.log("Deck finder passed: download, budget, placement, Pokémon, reset, mobile layout.");
} finally {
  await browser.close();
}
