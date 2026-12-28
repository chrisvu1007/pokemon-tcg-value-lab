// Run against a local static export, or verify the deployed GitHub Pages site.
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import {existsSync} from "node:fs";
import {readFile} from "node:fs/promises";
import {resolve} from "node:path";
const {chromium} = createRequire(import.meta.url)(process.env.PLAYWRIGHT_PACKAGE || "playwright");
const deployed = process.argv[2] === "--live";
const base = deployed ? "https://chrisvu1007.github.io/tcg/" : "http://127.0.0.1/tcg/";
const cloud = process.env.TCG_API_ORIGIN;
// To rehearse the Pages client locally, set TCG_API_ORIGIN to its build-time origin
// and TCG_LOCAL_API_PORT to the loopback FastAPI port. No cloud API is contacted.
const localPort = process.env.TCG_LOCAL_API_PORT;
if (cloud) {
  assert.match(cloud,/^https:\/\/(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/);
  assert(cloud.length <= 261 && !cloud.endsWith(".localhost"));
  if (!deployed) {
    assert.match(localPort ?? "", /^[1-9]\d{0,4}$/);
    assert(Number(localPort) < 65536);
  }
}
const realCards = deployed || Boolean(cloud) || existsSync(resolve(process.argv[2],"snapshot.js"));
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
    if (realCards && route.request().resourceType() === "image" &&
        ["https://assets.tcgdex.net","https://limitlesstcg.nyc3.cdn.digitaloceanspaces.com"].includes(new URL(url).origin))
      return route.continue();
    if (cloud && url.startsWith(cloud+"/api/v1/")) {
      const {pathname,search} = new URL(url);
      const method = route.request().method();
      if (method !== "GET" && !(method === "POST" && pathname === "/api/v1/recommendations")) {
        errors.push(method+" "+pathname);
        return route.abort();
      }
      if (deployed) return route.continue();
      // Model a separate HTTPS API origin, forwarding only public read operations.
      const response = await route.fetch({
        url:"http://127.0.0.1:"+localPort+pathname+search, maxRedirects:0
      });
      return route.fulfill({response,headers:{
        ...response.headers(), "access-control-allow-origin":new URL(base).origin
      }});
    }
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
  if (realCards) {
    await page.waitForFunction(()=>[...document.querySelectorAll("#fan img")].filter(img=>img.naturalWidth).length===3);
  } else await page.getByText("Synthetic demo",{exact:true}).first().waitFor();
  await page.locator('.destinations a').first().click();
  await page.locator("#card-choice option").first().waitFor({state:"attached"});
  await page.fill("#card-query",realCards ? "Fezandipiti ex" : "Granite Drake");
  if (realCards) {
    await page.waitForFunction(()=>document.querySelector("#card-match img")?.naturalWidth>0);
    await checkPreview();
  }
  await page.click("#add-card button");
  await page.getByText("1 copy",{exact:true}).waitFor();
  if (realCards) await page.locator("#owned-items p").filter({hasText:"of 1 copies priced"}).waitFor();
  await page.locator(".intro a").click();
  await page.getByText(/Choose your filters/).waitFor();
  await page.click("#search button[type=submit]");
  const price = page.locator(".pick-head strong").first();
  if (realCards) await price.waitFor();
  else assert.equal(await price.innerText(),"$44.42");
  await page.uncheck("#use-owned");
  if (!realCards) await page.getByText("$47.67",{exact:true}).waitFor();
  await page.locator("#picks summary").first().click();
  if (realCards) await checkPreview();
  else {
    await page.locator(".preview-name").first().hover();
    await page.getByText(/match win rate/i).first().waitFor();
    await page.keyboard.press("Escape");
  }
  await page.locator('.site nav a').last().click();
  await page.locator("tbody tr").first().waitFor();
  if (cloud) {
    assert.equal(new URL(await page.locator("#csv").getAttribute("href")).origin,cloud);
    await page.locator("#table tbody tr:first-child button").first().click();
    await page.locator("dialog .preview-name").first().waitFor();
  }
  if (realCards) await checkPreview();
  if (cloud) {
    await page.locator("dialog [aria-label='Close details']").click();
    for (const view of ["rankings","cards","decks","events","history","usage"]) {
      await page.locator('[data-view="'+view+'"]').click();
      await page.waitForURL(new RegExp("view="+view+"(&|$)"));
      await page.locator("#table tbody tr").first().waitFor();
    }
  }
  await page.locator(".guide").click();
  await page.locator(".methodology").waitFor();
  await page.locator(".wordmark").click();
  await page.setViewportSize({width:375,height:800});
  await page.locator(".destinations").waitFor();
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(errors,[]);
  console.log("Menu, collection, budget, preview, explorer, methodology and mobile navigation passed",base);
} finally {await browser.close();}
