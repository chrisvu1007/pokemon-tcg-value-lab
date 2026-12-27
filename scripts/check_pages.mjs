// Run against a local static export, or verify the deployed GitHub Pages site.
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import {readFile} from "node:fs/promises";
import {resolve} from "node:path";
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || "playwright");
const deployed = process.argv[2] === "--live";
const base = deployed ? "https://chrisvu1007.github.io/tcg/" : "http://127.0.0.1/tcg/";
const cloud = process.env.TCG_API_ORIGIN;
if (cloud) assert.match(cloud,/^https:\/\/[a-z0-9-]+\.onrender\.com$/);
const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH});
try {
  const page = await browser.newPage();
  page.setDefaultTimeout(20000);
  page.on("requestfailed",r=>console.warn(r.url(),r.failure()));
  const errors = [];
  page.on("pageerror", e=>errors.push(e.message));
  page.on("response", r=>{if(r.status()>=400) errors.push(r.status()+" "+r.url());});
  await page.route("**/*",async route=>{
    const url = route.request().url();
    if (deployed && route.request().resourceType() === "image" &&
        ["https://assets.tcgdex.net","https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com"].includes(new URL(url).origin))
      return route.continue();
    if (deployed && cloud && url.startsWith(cloud+"/api/v1/")) return route.continue();
    if(!url.startsWith(base)) { errors.push(url); return route.abort(); }
    if(deployed) return route.continue();
    const file = url.slice(base.length).split("?")[0] || "index.html";
    if(!/^[\w.-]+\.(js|html|css)$/.test(file)) return route.abort();
    const body = await readFile(resolve(process.argv[2],file));
    const contentType = file.endsWith(".js")?"application/javascript":file.endsWith(".css")?"text/css":"text/html";
    await route.fulfill({body,contentType:contentType+";charset=utf-8"});
  });
  await page.goto(base);
  async function checkPreview() {
    await page.locator(".preview-name").first().click();
    await page.waitForFunction(()=>document.querySelector(".preview-art img")?.naturalWidth>0);
    await page.locator(".preview-chart canvas").waitFor();
    await page.keyboard.press("Escape");
  }
  if (deployed) {
    await page.waitForFunction(()=>[...document.querySelectorAll("#fan img")].filter(img=>img.naturalWidth).length===3);
  } else await page.getByText("Synthetic demo",{exact:true}).first().waitFor();
  await page.locator('.destinations a').first().click();
  await page.locator("#card-choice option").first().waitFor({state:"attached"});
  await page.fill("#card-query",deployed ? "Fezandipiti ex" : "Granite Drake");
  if (deployed) {
    await page.waitForFunction(()=>document.querySelector("#card-match img")?.naturalWidth>0);
    await checkPreview();
  }
  await page.click("#add-card button");
  await page.getByText("1 copy",{exact:true}).waitFor();
  if (deployed) await page.locator("#owned-items p").filter({hasText:"of 1 copies priced"}).waitFor();
  await page.locator(".intro a").click();
  await page.getByText(/Choose your filters/).waitFor();
  await page.click("#search button[type=submit]");
  const price = page.locator(".pick-head strong").first();
  if (deployed) await price.waitFor();
  else assert.equal(await price.innerText(),"$44.42");
  await page.uncheck("#use-owned");
  if (!deployed) await page.getByText("$47.67",{exact:true}).waitFor();
  await page.locator("#picks summary").first().click();
  if (deployed) await checkPreview();
  else {
    await page.locator(".preview-name").first().hover();
    await page.getByText(/match win rate/i).first().waitFor();
    await page.keyboard.press("Escape");
  }
  await page.locator('.site nav a').last().click();
  await page.locator("tbody tr").first().waitFor();
  if (cloud) {
    await page.locator("#table tbody tr:first-child button").first().click();
    await page.locator("dialog .preview-name").first().waitFor();
  }
  if (deployed) await checkPreview();
  if (cloud) await page.keyboard.press("Escape");
  await page.locator(".guide").click();
  await page.locator(".methodology").waitFor();
  await page.locator(".wordmark").click();
  await page.setViewportSize({width:375,height:800});
  await page.locator(".destinations").waitFor();
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(errors,[]);
  console.log("Menu, collection, budget, preview, explorer, methodology and mobile navigation passed",base);
} finally {await browser.close();}
