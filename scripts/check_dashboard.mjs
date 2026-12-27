// Run with node scripts/check_dashboard.mjs http://127.0.0.1:18164
// Exercise the actual summary renderer without a browser or external dependencies.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const base = new URL(process.argv[2] || "http://127.0.0.1:8000");
assert.equal(base.hostname, "127.0.0.1");
const response = await fetch(new URL("/api/v1/quality", base), {redirect:"error"});
assert.equal(response.status, 200);
const report = await response.json();
assert.equal(report.data_mode, "fixture");

const elements = new Map();
function getElementById(id) {
  if (!elements.has(id)) elements.set(id, {
    dataset: {}, replaceChildren() {}, elements: {start:{}, end:{}, format:{}, min_support:{}},
  });
  return elements.get(id);
}
const document = { getElementById, createElement: () => ({style:{}, setAttribute(){}, append(){}}) };
const source = readFileSync(new URL("../app/static/app.js", import.meta.url), "utf8");
// The summary does not use the browser-only deck hover module.
const summarySource = source.slice(0, source.indexOf("function updateArchetypes"))
  .replace('import {cardName} from "./preview.js";', "");
const render = runInNewContext(summarySource
  + "\nupdateSummary", {document, URLSearchParams, URL});
render(report);
const displayed = id => getElementById(id).textContent;
const goodTime = displayed("refresh-time");
assert.match(goodTime, /UTC/);
assert.equal(displayed("valid-decks"), "12");
assert.equal(displayed("coverage"), "87.5%");
assert.ok(displayed("quality-body").includes("Last attempt #" + report.data.last_run.id));
console.log(goodTime, displayed("quality-body"));
assert.match(displayed("mapping-note"), /unresolved copies/);
report.data_mode = "live";
report.filters.price_provider = "none";
report.data.last_run = {
  id: 999, status: "partial", operation: "prices", started_at: "2027-01-01T12:00:00Z",
  finished_at: "2027-01-01T12:03:00Z", counters: {
    price_printings:25, price_missing_crosswalk:0, price_due:25, price_attempted:20, price_newly_priced:19, price_missing:1,
    price_failed:0, price_remaining:5, price_deferred:0, price_requests:20, price_retries:0,
  },
};
report.data.pending_window = {remaining: 5, discovered: 25, discovery_complete:false};
render(report);
assert.equal(displayed("refresh-time"), goodTime);
assert.match(displayed("quality-body"), /20 of 25 due printings attempted/);
assert.match(displayed("quality-body"), /5 remaining/);
assert.equal(displayed("coverage"), "Off");
assert.match(displayed("run-state"), /5 discovered events pending/);
assert.match(displayed("quality-body"), /discovery incomplete/);
report.data.last_run.status = "failed";
render(report);
assert.equal(displayed("refresh-time"), goodTime);
assert.match(displayed("quality-body"), /Last run failed/);
report.data.last_price_run = report.data.last_run;
report.data.last_run = {id:1000, operation:"resolve", status:"succeeded", counters:{}};
render(report);
assert.match(displayed("quality-body"), /Pricing run #999/);
assert.equal(displayed("refresh-time"), goodTime);
console.log("Dashboard fixture, partial, failed and unrelated attempt checks passed.");
