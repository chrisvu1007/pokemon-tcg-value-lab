// Run against a local static export, or verify the deployed GitHub Pages site.
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import {readFile} from "node:fs/promises";
import {resolve} from "node:path";
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || "playwright");
const deployed = process.argv[2] === "--live";
const base = deployed ? "https://chrisvu1007.github.io/tcg/" : "http://127.0.0.1/tcg/";
const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH});
try {
  const page = await browser.newPage();
  page.setDefaultTimeout(10000);
  const errors = [];
  page.on("pageerror", e=>errors.push(e.message));
  page.on("response", r=>{if(r.status()>=400) errors.push(r.status()+" "+r.url());});
  await page.route("**/*",async route=>{
    const url = route.request().url();
    if(!url.startsWith(base)) { errors.push(url); return route.abort(); }
    if(deployed) return route.continue();
    const file = url.slice(base.length).split("?")[0] || "index.html";
    if(!/^[\w.-]+\.(js|html|css)$/.test(file)) return route.abort();
    const body = await readFile(resolve(process.argv[2],file));
    const contentType = file.endsWith(".js")?"application/javascript":file.endsWith(".css")?"text/css":"text/html";
    await route.fulfill({body,contentType:contentType+";charset=utf-8"});
  });
  await page.goto(base);
  await page.getByText("Synthetic demo",{exact:true}).first().waitFor();
  await page.locator('.destinations a').first().click();
  await page.locator("#card-choice option").first().waitFor({state:"attached"});
  await page.fill("#card-query","Granite Drake");
  await page.click("#add-card button");
  await page.getByText("1 copy",{exact:true}).waitFor();
  await page.locator(".intro a").click();
  await page.getByText(/Choose your filters/).waitFor();
  await page.click("#search button[type=submit]");
  const price = page.locator(".pick-head strong").first();
  assert.equal(await price.innerText(),"$44.42");
  await page.uncheck("#use-owned");
  await page.getByText("$47.67",{exact:true}).waitFor();
  await page.locator("#picks summary").first().click();
  await page.locator(".preview-name").first().hover();
  await page.getByText(/match win rate/i).first().waitFor();
  await page.keyboard.press("Escape");
  await page.locator('.site nav a').last().click();
  await page.locator("tbody tr").first().waitFor();
  await page.locator(".guide").click();
  await page.locator(".methodology").waitFor();
  await page.locator(".wordmark").click();
  await page.setViewportSize({width:375,height:800});
  await page.locator(".destinations").waitFor();
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(errors,[]);
  console.log("Menu, collection, budget, preview, explorer, methodology and mobile navigation passed",base);
} finally {await browser.close();}
