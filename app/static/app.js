const node = (id) => document.getElementById(id);
const form = node("filters");
const API = "/api/v1";
const limit = 15;
const number = new Intl.NumberFormat("en-US");
const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const utc = new Intl.DateTimeFormat("en-US", {
  month: "short", day: "numeric", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "UTC",
});
const fmt = (value) => value == null ? "—" : number.format(Number(value));
const pct = (value) => value == null ? "—" : (Number(value) * 100).toFixed(1) + "%";
const price = (value) => value == null ? "—" : usd.format(Number(value));
const time = (value) => value ? utc.format(new Date(value)) + " UTC" : "—";
const statusName = {
  priced: "Observed", no_eligible_observation: "No eligible observation",
  unknown_source_time: "Source time unknown", stale_or_future_source_time: "Outside freshness window",
  pricing_disabled: "Pricing disabled",
};

const meta = {
  rankings: ["Card value rankings", "/rankings/value"],
  cards: ["Card catalog", "/cards"],
  decks: ["Deck budgets", "/decks"],
  events: ["Tournaments", "/tournaments"],
};
const state = {
  view: "rankings", sort: "value", offset: 0, unpriced: false, search: "",
  filters: new URLSearchParams(), requests: null, detailRequests: null, archetypes: new Set(),
};

function el(tag, text, className) {
  const element = document.createElement(tag);
  if (text != null) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function label(text, control) {
  const element = el("label", text);
  element.append(control);
  return element;
}

function safeLink(url, text) {
  try {
    const checked = new URL(url);
    if (checked.protocol !== "https:") return el("span", text);
    const link = el("a", text);
    link.href = checked.href;
    link.rel = "noopener noreferrer";
    link.target = "_blank";
    return link;
  } catch {
    return el("span", text);
  }
}

function linkButton(text, action) {
  const button = el("button", text, "link-button");
  button.type = "button";
  button.addEventListener("click", action);
  return button;
}

function cell(text, sub, className) {
  const value = el("div", null, className);
  value.append(typeof text === "string" ? el("span", text) : text);
  if (sub) value.append(el("small", sub));
  return value;
}

function renderTable(table, headings, data, numeric = []) {
  const header = el("thead");
  const headRow = el("tr");
  headings.forEach((heading, index) => {
    const th = el("th", heading, numeric.includes(index) ? "numeric" : "");
    th.scope = "col";
    headRow.append(th);
  });
  header.append(headRow);
  const body = el("tbody");
  data.forEach((record) => {
    const row = el("tr");
    record.forEach((value, index) => {
      const column = el("td", null, numeric.includes(index) ? "numeric" : "");
      column.append(typeof value === "string" ? document.createTextNode(value) : value);
      row.append(column);
    });
    body.append(row);
  });
  table.replaceChildren(header, body);
}

async function fetchJSON(path, parameters, signal) {
  const response = await fetch(API + path + "?" + parameters, { signal });
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    if (response.status === 503) throw new Error("The database is unavailable. Check the service readiness endpoint.");
    throw new Error(payload.detail?.message || "The request failed (HTTP " + response.status + ").");
  }
  return response.json();
}

function withFilters(values) {
  const params = new URLSearchParams(state.filters);
  Object.entries(values).forEach(([key, value]) => params.set(key, value));
  return params;
}

function updateSummary(report) {
  const cohort = report.cohort;
  const { data, filters } = report;
  const badge = node("mode");
  badge.hidden = false;
  badge.dataset.mode = report.data_mode;
  badge.textContent = report.data_mode === "fixture" ? "DEMO / SYNTHETIC" : "LIVE";
  ["start", "end", "format", "min_support"].forEach((field) => {
    form.elements[field].value = filters[field];
    state.filters.set(field, filters[field]);
  });
  node("refresh-time").textContent = time(
    data.last_run?.finished_at || data.last_successful_refresh?.finished_at,
  );
  node("tournaments").textContent = fmt(cohort.tournaments);
  node("events-note").textContent = fmt(cohort.tournaments_with_valid_decks) + " with valid lists";
  node("valid-decks").textContent = fmt(cohort.valid_decks);
  node("decks-note").textContent = fmt(cohort.valid_decks) + " of " + fmt(cohort.entries) + " standings";
  node("mapping").textContent = pct(cohort.mapping_coverage);
  node("mapping-note").textContent = fmt(cohort.matched_refs) + " of " + fmt(cohort.distinct_refs) + " unique references";
  node("coverage").textContent = pct(cohort.price_coverage);
  node("price-note").textContent = filters.price_provider === "none"
    ? "Price collection disabled"
    : fmt(cohort.priced_identities) + " of " + fmt(cohort.mapped_identities) + " mapped identities";
  node("quality-body").textContent =
    fmt(cohort.excluded_decks) + " excluded decklists · " + fmt(cohort.dropped_entries) + " dropped entries · "
    + fmt(cohort.quarantined_entries) + " quarantined entries · Latest eligible price " + time(cohort.latest_price_observed_at)
    + " · Last run " + (data.last_run?.status ?? "unavailable");
  const exclusions = data.excluded_decks.map((item) => el("li", item.reason.replaceAll("_", " ") + " · " + item.count));
  const unresolved = data.unresolved_examples.slice(0, 5).map((item) =>
    el("li", [item.raw_name, item.raw_set, item.raw_number, item.reason?.replaceAll("_", " ")].filter(Boolean).join(" · ")),
  );
  node("quality-issues").replaceChildren(...exclusions, ...unresolved);
  node("sources").replaceChildren(...report.sources.map((source) =>
    source.url ? safeLink(source.url, source.name) : el("span", source.name),
  ));
}

function updateArchetypes(report) {
  const choices = node("archetype-options");
  report.data.forEach((row) => {
    if (row.archetype && !state.archetypes.has(row.archetype)) {
      state.archetypes.add(row.archetype);
      const option = el("option");
      option.value = row.archetype;
      choices.append(option);
    }
  });
  node("archetypes").hidden = state.view !== "decks" || report.data.length === 0;
  if (node("archetypes").hidden) return;
  const panel = el("div", null, "table-wrap archetype-table");
  const table = el("table");
  table.setAttribute("aria-label", "Archetype budget summaries");
  renderTable(table, ["Archetype", "Decks", "Complete prices", "Median complete cost", "Copy coverage"],
    report.data.map((r) => [r.archetype || "Unknown", fmt(r.decks), fmt(r.complete_decks),
      price(r.median_complete_cost), pct(r.price_coverage)]), [1, 2, 3, 4]);
  panel.append(table);
  node("archetypes").replaceChildren(panel);
}

function rankTable(table, records) {
  renderTable(table,
    ["Card", "Usage", "Copies", "Match win rate", "Deck support", "Price (USD)", "Usage / USD"],
    records.map((row) => [
      cell(linkButton(row.display_name, () => showCard(row.id)), row.category + " · " + row.price.provider_card_id),
      pct(row.usage_rate), fmt(row.copies_total),
      cell(pct(row.match_win_rate), row.wins + " W / " + row.losses + " L / " + row.ties + " T"),
      fmt(row.decks_with_card), cell(price(row.price_usd), row.price.variant),
      el("span", fmt(row.value_score), "score"),
    ]), [1, 2, 3, 4, 5, 6]);
}

function cardTable(table, records) {
  renderTable(table, ["Card", "Set IDs", "Usage", "Deck support", "Price availability"],
    records.map((row) => [
      cell(linkButton(row.display_name, () => showCard(row.id)), row.category),
      row.sets.join(", "), pct(row.usage_rate), fmt(row.decks_with_card),
      el("span", statusName[row.price_status] || row.price_status, row.price_status === "priced" ? "avail" : ""),
    ]), [2, 3]);
}

function deckTable(table, records) {
  renderTable(table, ["Deck", "Placing", "Copies priced", "Known subtotal", "Complete estimate"],
    records.map((row) => [
      cell(linkButton(row.archetype ?? "Unknown archetype", () => showDeck(row.id)), row.tournament_name),
      fmt(row.placing), fmt(row.priced_copies) + " / 60", price(row.known_subtotal),
      row.complete_estimate == null ? "Incomplete" : el("span", price(row.complete_estimate), "avail"),
    ]), [1, 2, 3, 4]);
}

function eventTable(table, records) {
  renderTable(table, ["Tournament", "Start (UTC)", "Reported players", "Valid lists", "List coverage"],
    records.map((row) => [
      cell(row.source_url ? safeLink(row.source_url, row.name) : el("strong", row.name),
        (row.platform || row.source) + " · " + row.completion_status.replaceAll("_", " ")),
      time(row.starts_at), fmt(row.reported_players), fmt(row.valid_decks), pct(row.deck_coverage),
    ]), [2, 3, 4]);
}

function renderResults(report) {
  const table = node("table");
  const { data, pagination } = report;
  const status = node("status");
  const description = node("description");
  const csv = node("csv");
  csv.hidden = state.view !== "rankings" || data.length === 0;
  csv.href = API + "/rankings/value.csv?" + withFilters({ offset: state.offset, limit, sort: state.sort });
  if (state.view === "rankings") {
    rankTable(table, data);
    description.textContent = "Usage percentage points per dollar, with a " + price(report.filters.price_floor_usd)
      + " price floor. CSV exports the visible page.";
    status.textContent = data.length ? fmt(report.ranking_coverage.skipped_unpriced)
      + " supported identities skipped for missing or ineligible prices." : "No eligible priced cards match these filters. Use All cards to inspect coverage.";
  } else {
    const tables = { cards: cardTable, decks: deckTable, events: eventTable };
    tables[state.view](table, data);
    description.textContent = {
      cards: "Gameplay identities and their printing sets, including cards with unavailable prices.",
      decks: "Current replacement costs. Complete estimates require prices for all 60 copies.",
      events: "Public completed events in the selected date window and format.",
    }[state.view];
    status.textContent = data.length ? "" : "No records match these filters.";
  }
  node("table-wrap").hidden = data.length === 0;
  node("pagination").hidden = pagination.total === 0;
  node("previous").disabled = state.offset === 0;
  node("next").disabled = state.offset + limit >= pagination.total;
  node("page-info").textContent = data.length
    ? fmt(state.offset + 1) + "–" + fmt(state.offset + data.length) + " of " + fmt(pagination.total)
    : "0 of " + fmt(pagination.total);
}

function renderControls() {
  const controls = node("view-controls");
  controls.replaceChildren();
  if (state.view === "rankings") {
    const sort = el("select");
    [["value", "Value score"], ["usage", "Usage"], ["price", "Lowest price"],
      ["win_rate", "Match win rate"], ["copies", "Copies"], ["name", "Name"]].forEach(([value, text]) => {
      const option = el("option", text);
      option.value = value;
      sort.append(option);
    });
    sort.value = state.sort;
    sort.addEventListener("change", () => { state.sort = sort.value; state.offset = 0; load(); });
    controls.append(label("Sort by", sort));
  } else if (state.view === "cards") {
    const search = el("input");
    search.type = "search";
    search.placeholder = "Card name";
    search.maxLength = 160;
    search.value = state.search;
    search.addEventListener("change", () => { state.search = search.value.trim(); state.offset = 0; load(); });
    const unpriced = el("input");
    unpriced.type = "checkbox";
    unpriced.checked = state.unpriced;
    unpriced.addEventListener("change", () => { state.unpriced = unpriced.checked; state.offset = 0; load(); });
    const checkbox = label("Unpriced only", unpriced);
    checkbox.className = "check";
    controls.append(label("Search cards", search), checkbox);
  }
}

async function load() {
  state.requests?.abort();
  const controller = new AbortController();
  state.requests = controller;
  const { signal } = controller;
  const status = node("status");
  status.className = "status";
  status.textContent = "Loading tournament analytics…";
  node("table-wrap").hidden = true;
  node("pagination").hidden = true;
  node("csv").hidden = true;
  node("archetypes").hidden = true;
  node("results-title").textContent = meta[state.view][0];
  const params = withFilters({ limit, offset: state.offset });
  if (state.view === "rankings") params.set("sort", state.sort);
  if (state.view === "cards") {
    params.set("unpriced", state.unpriced);
    if (state.search) params.set("name", state.search);
  }
  try {
    const [summary, result, archetypeData] = await Promise.all([
      fetchJSON("/quality", state.filters, signal),
      fetchJSON(meta[state.view][1], params, signal),
      fetchJSON("/archetypes", withFilters({ limit: 100 }), signal),
    ]);
    if (signal.aborted) return;
    updateSummary(summary);
    updateArchetypes(archetypeData);
    renderResults(result);
  } catch (error) {
    if (signal.aborted) return;
    status.className = "status error";
    status.textContent = error.message;
  }
}

function chart(canvas, points) {
  const ctx = canvas.getContext("2d");
  const width = canvas.width;
  const height = canvas.height;
  const x0 = 68, x1 = width - 38, y0 = 19, y1 = height - 30;
  const timestamps = points.map((p) => new Date(p.observed_at).getTime());
  const amounts = points.map((p) => Number(p.amount));
  const minT = Math.min(...timestamps), maxT = Math.max(...timestamps);
  const low = Math.min(...amounts), high = Math.max(...amounts);
  const pad = Math.max((high - low) / 6, 0.01);
  const min = Math.max(0, low - pad), max = high + pad;
  ctx.clearRect(0, 0, width, height);
  ctx.font = "12px system-ui";
  ctx.strokeStyle = "#38445e";
  ctx.fillStyle = "#b9c3d5";
  for (let i = 0; i < 4; i++) {
    const y = y0 + i * (y1 - y0) / 3;
    ctx.beginPath(); ctx.moveTo(x0, y); ctx.lineTo(x1, y); ctx.stroke();
    ctx.fillText(price(max - (max - min) * i / 3), 9, y + 4);
  }
  const stamp = (value) => new Date(value).toISOString().slice(0, 10);
  ctx.fillText(stamp(minT), x0, height - 9);
  if (maxT !== minT) ctx.fillText(stamp(maxT), x1 - 66, height - 9);
  ctx.fillStyle = "#f9cb6e";
  points.forEach((point, index) => {
    const x = minT === maxT ? (x0 + x1) / 2 : x0 + (timestamps[index] - minT) / (maxT - minT) * (x1 - x0);
    const y = y1 - (Number(point.amount) - min) / (max - min) * (y1 - y0);
    ctx.beginPath(); ctx.arc(x, y, 5, 0, 2 * Math.PI); ctx.fill();
  });
}

function historyChart(container, report) {
  container.append(el("h3", "Observed price history"));
  if (!report.data.length) {
    container.append(el("p", "No observations for the selected source and dates."));
    return;
  }
  const series = new Map();
  report.data.forEach((point) => {
    const key = [point.provider_card_id, point.variant, point.condition, point.origin].join(" · ");
    if (!series.has(key)) series.set(key, []);
    series.get(key).push(point);
  });
  const choice = el("select");
  for (const seriesName of series.keys()) choice.append(el("option", seriesName));
  const chartCanvas = el("canvas");
  chartCanvas.width = 720;
  chartCanvas.height = 165;
  chartCanvas.setAttribute("role", "img");
  const table = el("table");
  const wrap = el("div", null, "table-wrap");
  wrap.append(table);
  const note = el("p");
  const redraw = () => {
    const points = series.get(choice.value);
    chartCanvas.setAttribute("aria-label", "Scatter plot of " + points.length + " observed USD prices. Values follow in a table.");
    chart(chartCanvas, points);
    note.textContent = points.length === 1 ? "One observation in this series." : "Each point represents one recorded observation.";
    renderTable(table, ["Observed (UTC)", "USD", "Source timestamp (UTC)"],
      points.map((point) => [time(point.observed_at), price(point.amount), time(point.provider_as_of)]), [1]);
  };
  choice.addEventListener("change", redraw);
  container.append(el("p", "Showing the latest " + report.data.length + " of " + report.pagination.total + " points in the selected window."));
  container.append(label("Printing and variant series", choice), chartCanvas, note, wrap);
  redraw();
}

function startDetail() {
  state.detailRequests?.abort();
  const controller = new AbortController();
  state.detailRequests = controller;
  const detail = node("detail");
  if (!detail.open) detail.showModal();
  node("detail-title").textContent = "Loading details…";
  node("detail-content").replaceChildren();
  return controller.signal;
}

async function showCard(id) {
  const signal = startDetail();
  const container = node("detail-content");
  try {
    const [identity, stats, history] = await Promise.all([
      fetchJSON("/cards/" + id, state.filters, signal),
      fetchJSON("/cards/" + id + "/stats", state.filters, signal),
      fetchJSON("/cards/" + id + "/prices", withFilters({ limit: 100 }), signal),
    ]);
    if (signal.aborted) return;
    const row = stats.data;
    node("detail-title").textContent = row.display_name;
    container.append(
      el("p", fmt(row.decks_with_card) + " of " + fmt(stats.cohort.valid_decks) + " decks · " + pct(row.usage_rate)
        + " usage · " + fmt(row.copies_total) + " copies"),
      el("p", "Match win rate " + pct(row.match_win_rate) + " over " + fmt(row.match_denominator)
        + " decisive entry results · " + fmt(row.ties) + " ties · Top-" + stats.filters.top_k
        + " " + fmt(row.top_placements) + " / " + fmt(row.top_denominator)),
      el("p", row.price ? [price(row.price.amount), row.price.provider, row.price.provider_card_id,
        row.price.variant, row.price.basis.replaceAll("_", " "), time(row.price.observed_at)].join(" · ")
        : statusName[row.price_status]),
      el("h3", "Printings"),
    );
    const printings = el("ul");
    identity.data.printings.forEach((p) => printings.append(el("li",
      [p.set_name, p.local_number, p.provider_card_id, p.rarity].filter(Boolean).join(" · "),
    )));
    container.append(printings);
    historyChart(container, history);
  } catch (error) {
    if (!signal.aborted) container.append(el("p", error.message));
  }
}

async function showDeck(id) {
  const signal = startDetail();
  const container = node("detail-content");
  try {
    const report = await fetchJSON("/decks/" + id, state.filters, signal);
    if (signal.aborted) return;
    const row = report.data;
    node("detail-title").textContent = row.archetype || "Unknown archetype";
    container.append(
      el("p", row.tournament_name + " · Placing " + fmt(row.placing) + " · " + fmt(row.total_quantity) + " copies"),
      el("p", "Known subtotal " + price(row.known_subtotal) + " · " + fmt(row.priced_copies) + " of 60 copies priced"),
      el("p", row.complete_estimate == null ? "Complete estimate unavailable." : "Complete estimate " + price(row.complete_estimate)),
    );
    const table = el("table");
    const wrap = el("div", null, "table-wrap");
    renderTable(table, ["Card reference", "Copies", "Mapping", "Reference price"], row.cards.map((card) => [
      cell(el("span", card.raw_name), [card.raw_set, card.raw_number].filter(Boolean).join(" ")),
      fmt(card.quantity), card.status.replaceAll("_", " "), price(card.price?.amount),
    ]), [1, 3]);
    wrap.append(table);
    container.append(wrap);
  } catch (error) {
    if (!signal.aborted) container.append(el("p", error.message));
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  state.filters = new URLSearchParams();
  for (const [name, value] of new FormData(form)) if (value.trim()) state.filters.set(name, value.trim());
  state.offset = 0;
  load();
});
form.addEventListener("reset", () => {
  state.filters = new URLSearchParams();
  state.offset = 0;
  load();
});
node("views").querySelectorAll("button").forEach((button) => button.addEventListener("click", () => {
  state.view = button.dataset.view;
  state.offset = 0;
  node("views").querySelectorAll("button").forEach((item) => item.setAttribute("aria-pressed", String(item === button)));
  renderControls();
  load();
}));
node("previous").addEventListener("click", () => { state.offset = Math.max(0, state.offset - limit); load(); });
node("next").addEventListener("click", () => { state.offset += limit; load(); });
node("detail").addEventListener("close", () => state.detailRequests?.abort());
renderControls();
load();

