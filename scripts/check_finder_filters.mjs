import assert from "node:assert/strict";
import {createRequire} from "node:module";
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || "playwright");
const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH});
try {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  const articles = page.locator("#picks article");
  const slider = page.locator("#budget");
  const ready = () => page.getByText(/Choose your filters/).waitFor();
  async function find() {
    const response = page.waitForResponse(r => r.url().includes("/api/v1/recommendations?"));
    await page.locator("#search button[type=submit]").click();
    const report = await (await response).json();
    await page.locator("#search button[type=submit]:enabled").waitFor();
    return report;
  }
  await page.goto("http://127.0.0.1:18165/recommend");
  await ready();
  assert.equal(await articles.count(),0);
  await slider.fill("50");
  assert.equal(await page.locator("#cap").textContent(),"$50");
  await page.locator("[name=important_only]").check();
  await ready();
  assert.equal(await articles.count(),0);
  const result = await find();
  assert.equal(result.filters.important_only,true);
  assert(result.data.picks.length > 0);
  assert(result.data.picks.every(p => p.reported_players >= 256 && p.cost != null && +p.cost <= 50));
  console.log("Filtered picks",result.data.picks.length);
  await page.locator("[type=reset]").click();
  await ready();
  assert.equal(await articles.count(),0);
  assert.equal(await page.locator("#cap").textContent(),"Unlimited");
  assert(!await page.locator("[name=important_only]").isChecked());
  await page.locator("[name=mode]").selectOption("performance");
  const {data} = await find();
  for (const p of data.picks.filter(p => p.approximate_cost != null)) {
    const total = p.items.reduce((n,c) => n + Number(c.unit_price ?? c.estimated_unit_price)*c.quantity,0);
    assert(Math.abs(total-Number(p.approximate_cost)) < 0.001);
    assert.equal(p.cost,null);
    const article = articles.filter({has:page.getByText(p.family,{exact:true})}).first();
    assert.match(await article.innerText(), /Approx\./);
    if (p.items.filter(c => c.unit_price == null).every(c => c.retry_at)) {
      assert(await article.getByText("Refresh missing prices").isDisabled());
    }
    console.log(p.family,total.toFixed(2));
  }
  assert.deepEqual(errors,[]);
} finally { await browser.close(); }
