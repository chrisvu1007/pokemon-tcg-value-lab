import {cardName} from "./preview.js";
import {initCollection, inventory} from "./collection.js";
const form = document.querySelector("#search");
const fields = form.elements;
const unlimited = () => fields.budget.value === fields.budget.max;
function updateBudget() {
  const label = unlimited() ? "Unlimited" : "$" + fields.budget.value;
  document.querySelector("#cap").textContent = label;
  fields.budget.setAttribute("aria-valuetext", label);
}
fields.budget.oninput = updateBudget;
updateBudget();
const summary = document.querySelector("#summary");
const picks = document.querySelector("#picks");
const badge = document.querySelector("#dataset");
const api = "/api/v1/recommendations";
const money = new Intl.NumberFormat("en-US", {style:"currency", currency:"USD"});
const percent = value => (100 * Number(value)).toFixed(1) + "%";
const groups = {pokemon:"Pokémon", trainer:"Trainer", energy:"Energy"};

function node(tag, text, cls) {
  const item = document.createElement(tag);
  if (text != null) item.textContent = text;
  if (cls) item.className = cls;
  return item;
}

function action(label, fn) {
  const button = node("button", label, "outline");
  button.type = "button";
  button.onclick = fn;
  return button;
}

function setOptions(select, values) {
  const current = select.value;
  select.replaceChildren(select.options[0], ...values.map(v => new Option(v, v)));
  select.value = values.includes(current) ? current : "";
}

let families = {};
function updateVariants() {
  const choices = families[fields.family.value] || Object.values(families).flat().sort();
  setOptions(fields.archetype, choices);
}
fields.family.onchange = updateVariants;

function cardList(deck) {
  const details = node("details");
  details.append(node("summary", "View all 60 cards"));
  const lines = [];
  for (const [category, label] of Object.entries(groups)) {
    const cards = deck.items.filter(c => c.category === category);
    if (!cards.length) continue;
    const title = label + ": " + cards.reduce((n,c) => n + c.quantity, 0);
    details.append(node("h3", title));
    lines.push(title);
    for (const c of cards) {
      const line = [c.quantity,c.name,c.set_code,c.number].filter(Boolean).join(" ");
      const row = node("div", null, "item");
      const info = node("span");
      info.append(c.quantity + " ", cardName(c.name, c, deck.filters),
        " " + [c.set_code, c.number].filter(Boolean).join(" "));
      if (deck.showRotation && c.exposure !== "retained") {
        info.append(node("small", c.exposure === "unknown" ? "Mark unknown" :
          (c.core_exposed ? "H · family core · " : c.variant_core_exposed ? "H · variant core · " : "H · ") +
          percent(c.inclusion) + " family · " + percent(c.variant_inclusion) + " variant", "risk"));
      }
      const unit = c.unit_price ?? c.estimated_unit_price;
      const purchase = !c.needed ? "$0.00 to buy" : unit == null ? "No quote" :
        (c.unit_price == null ? "Est. " : "") + money.format(unit) + " × " + c.needed +
        " = " + money.format(unit * c.needed) + (c.priced_printing ? " · " + c.priced_printing : "");
      row.append(info, node("small", (c.owned ? c.owned + " owned · " : "") + purchase));
      details.append(row);
      lines.push(line);
    }
    lines.push("");
  }
  details.append(action("Download list (.txt)", () => {
    const link = node("a");
    link.href = URL.createObjectURL(new Blob([lines.join("\n")], {type:"text/plain;charset=utf-8"}));
    link.download = "deck-" + deck.deck_id + ".txt";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }));
  return details;
}

function renderDeck(deck, data) {
  const count = (n, one, many = one + "s") => n + " " + (n === 1 ? one : many);
  const sample = (n, events) => count(n, "entry", "entries") + " · " + count(events,"event");
  const card = node("article");
  const head = node("div", null, "pick-head");
  const title = node("div");
  title.append(node("small", deck.efficient ? "Efficient pick" :
    data.mode === "performance" ? "Placement only" : "Alternative"), node("h2",deck.family));
  title.append(node("p","Variant · " + deck.archetype +
    (!deck.reviewed && data.quote_limit ? " · Unreviewed label" : "")));
  const total = deck.cost != null ? money.format(deck.cost) : deck.approximate_cost != null
    ? "Approx. " + money.format(deck.approximate_cost) : "Total unavailable";
  head.append(title, node("strong", total));
  const heroes=node("div",null,"hero-cards");
  for(const representative of deck.representatives) {
    const figure=node("figure");
    const image=node("img"); image.src=representative.image_url; image.alt=representative.display_name;
    image.loading="lazy"; image.onerror=()=>{image.removeAttribute("src"); figure.classList.add("image-missing");};
    figure.append(image,node("figcaption",representative.display_name+" · "+representative.copies+
      " of "+representative.total_copies+" family lists"));
    heroes.append(figure);
  }
  card.append(heroes);
  const stats = node("div",null,"stats");
  for (const [label, value, note] of [
    ["Family placement",percent(deck.strength),sample(deck.submissions,deck.events)],
    ["Variant placement",percent(deck.variant_strength),sample(deck.variant_submissions,deck.variant_events)],
    ["List placement",percent(deck.list_strength),count(deck.list_submissions,"submission")]
  ]) {
    const stat = node("div");
    stat.append(node("span",label),node("strong",value),node("small",note));
    stats.append(stat);
  }
  const event = node("p","Best finish · " + deck.finish_position + " of " + deck.reported_players + " · ");
  const source = node("span",deck.tournament);
  if (deck.source_url?.startsWith("https://play.limitlesstcg.com/") ||
      deck.source_url?.startsWith("https://limitlesstcg.com/tournaments/")) {
    const link = node("a",deck.tournament);
    link.href = deck.source_url;
    event.append(link);
  } else event.append(source);
  event.append(" · " + deck.starts_at.slice(0,10));
  card.append(head);
  if (deck.owned_copies) {
    card.append(node("p",deck.owned_copies + " owned · " + (60-deck.owned_copies) +
      " to buy · " + money.format(deck.savings) + " saved on quoted cards"));
  }
  if (deck.cost == null) {
    const subtotal = deck.priced_copies ? money.format(deck.known_subtotal) + " quoted" : "No quotes";
    const suffix = deck.approximate_cost == null ? " unpriced" : " estimated using comparable cards";
    card.append(node("p",subtotal + " for " + deck.priced_copies + "/" + (60-deck.owned_copies) + " needed copies · " +
      (60 - deck.owned_copies - deck.priced_copies) + suffix));
  }
  if (deck.variant_submissions === 1) card.append(node("p",
    "Only one result for this variant. Its placement may not reflect typical performance.", "risk"));
  deck.showRotation = data.rotation;
  if (data.rotation) {
    card.append(node("p", "Mark H scenario · " + deck.core_exposed + " family core · " +
      deck.variant_core_exposed + " variant core · " + deck.exposed_copies + "/60 exposed copies · " +
      deck.unknown_copies + " unknown", "risk"));
    for (const [key,label] of [["core_exposed","Family"],["variant_core_exposed","Variant"]]) {
      const names = [...new Set(deck.items.filter(c => c[key]).map(c => c.name))];
      if (names.length) card.append(node("p",label + " at risk · " + names.join(" · ")));
    }
  }
  const overlap = n => n == null ? "—" : n.toFixed(1) + " / 60";
  card.append(stats,event,node("p","Average shared copies · Other variants in this family " +
    overlap(deck.sibling_copies) + " · Other families " + overlap(deck.shared_copies)),cardList(deck));
  if (!data.split_variants && data.families[deck.family]?.length > 1) {
    card.append(action("Compare variants (" + data.families[deck.family].length + ")", () => {
      fields.family.value = deck.family;
      updateVariants();
      fields.archetype.value = "";
      fields.split_variants.value = "true";
      load();
      form.scrollIntoView();
    }));
  }
  if (data.quote_limit && deck.cost == null) {
    const gaps = deck.items.filter(c => c.needed && c.unit_price == null);
    const retry = gaps.length && gaps.every(c => c.retry_at)
      ? new Date(Math.min(...gaps.map(c => Date.parse(c.retry_at)))) : null;
    if (retry && retry > new Date()) {
      const status = node("small","No quote returned. Next price check available " + retry.toLocaleString());
      const button = action("Refresh missing prices", () => refresh(deck.deck_id));
      button.disabled = true;
      button.dataset.retry = retry.getTime();
      card.append(button,status);
    } else {
    card.append(action("Refresh missing prices", () => refresh(deck.deck_id)),
      node("small","TCGdex · up to " + data.quote_limit + " requests per click. Fresh quotes stay local."));
    }
  }
  picks.append(card);
}

function busy(on) {
  document.querySelector("#collection").inert = on;
  for (const el of [...form.elements, ...document.querySelectorAll("#picks button, #summary button")])
    el.disabled = on || Number(el.dataset.retry) > Date.now();
}
setInterval(() => {
  if (fields.mode.disabled) return;
  for (const button of picks.querySelectorAll("[data-retry]")) {
    if (Number(button.dataset.retry) <= Date.now()) {
      button.disabled = false;
      button.nextElementSibling.textContent = "Ready to retry.";
      delete button.dataset.retry;
    }
  }
}, 15000);

async function refresh(id) {
  busy(true);
  summary.textContent = "Checking cached prices and requesting missing quotes…";
  try {
    const response = await fetch(api + "/" + id + "/quote", {method:"POST", headers:{"X-Deck-Quote":"refresh"}});
    if (!response.ok) throw new Error(response.status === 409 ? "Another collector is running." : "Price update failed.");
    const {counts, status} = await response.json();
    await load("Price check " + status + " · " + counts.price_requests + " requests · " +
      counts.price_newly_priced + " new quotes · " + counts.price_remaining + " pending · " +
      counts.price_missing + " unavailable · " + counts.price_deferred + " deferred.");
  } catch (err) {
    summary.textContent = err.message;
    busy(false);
  }
}

let lastLimit = 0;
async function load(note = "", limit = fields.family.value && fields.split_variants.value === "true" ? 20 : 5) {
  lastLimit = limit;
  if (!unlimited()) fields.mode.value = "value";
  const params = new URLSearchParams([...new FormData(form)].filter(([,v]) => v !== ""));
  if (unlimited()) params.delete("budget");
  if (limit) params.set("limit",limit);
  else params.set("options_only","true");
  busy(true);
  picks.replaceChildren();
  summary.textContent = "Comparing submitted lists…";
  try {
    const cards = inventory();
    const response = await fetch(api + "?" + params, Object.keys(cards).length && limit ? {
      method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(cards)
    } : {});
    if (!response.ok) throw new Error("Could not load recommendations. Check your filters and retry.");
    const {data, filters, data_mode, cohort} = await response.json();
    for (const deck of data.picks) deck.filters = filters;
    families = data.families;
    setOptions(fields.family, Object.keys(families));
    updateVariants();
    setOptions(fields.pokemon, data.pokemon);
    fields.min_support.placeholder = filters.min_support;
    if (!filters.important_only) fields.min_support.dataset.default = filters.min_support;
    badge.dataset.mode = data_mode;
    badge.textContent = data_mode === "fixture" ? "Synthetic demo · Standard" : "Private data · Standard";
    summary.textContent = filters.start + " to " + filters.end + " (exclusive UTC) · " +
      data.priced_lists + " of " + data.matching_lists + " matching lists with complete purchase estimates · " +
      data.picks.length + " of " + data.eligible_archetypes + (data.split_variants ? " variants shown" : " families shown");
    if (!limit) {
      summary.textContent = "Choose your filters and select Find decks.";
      return;
    }
    if (Object.keys(cards).length) summary.append(node("p","Prices show what you still need to buy. Owned copies cost $0."));
    if (filters.important_only) {
      summary.append(node("p",cohort.tournaments + " verified Masters championships · " +
        cohort.valid_decks + " published top 16 lists · 256+ players (project cutoff). " +
        "Placement and usage describe top finishers only."));
      if (!cohort.tournaments) {
        summary.append(node("p","No verified championships in this period."));
        return;
      }
    } else if (data_mode === "live") {
      summary.append(node("p","Community events and published championship top 16 lists within this date range."));
    }
    if (note) summary.append(node("p",note));
    if (fields.rotation.value === "true" && !data.rotation)
      summary.append(node("p","No mark H evidence for this dataset. Showing the usual ranking."));
    if (!data.matching_lists) summary.append(node("p","No matching lists. Try lowering the minimum entry count or clearing filters."));
    else if (data.mode === "value" && data.priced_lists < data.matching_lists) {
      summary.append(node("p",data.picks.length ? "Only complete purchase estimates compete on cost." :
        "No verified budget match. Explore unpriced candidates by placement without a budget."));
      summary.append(action("Explore by placement", () => {
        fields.budget.value = fields.budget.max;
        updateBudget();
        fields.mode.value = "performance";
        load();
      }));
    } else if (!data.picks.length) summary.append(node("p","No priced list fits this budget."));
    if (data.mode === "performance" && data.priced_lists) {
      summary.append(action("Compare priced decks", () => { fields.mode.value = "value"; load(); }));
    }
    data.picks.forEach(deck => renderDeck(deck,data));
    if (data.picks.length < data.eligible_archetypes && limit < 20)
      picks.append(action("Show more decks", () => load("", limit + 5)));
  } catch (err) {
    summary.textContent = err.message;
  } finally { busy(false); }
}

form.onsubmit = e => { e.preventDefault(); load(); };
fields.important_only.onchange = () => {
  fields.min_support.placeholder = fields.important_only.checked ? "3" : fields.min_support.dataset.default;
  load("",0);
};
form.onreset = () => setTimeout(() => {
  fields.family.value = fields.archetype.value = "";
  updateBudget();
  load("", 0);
}, 0);
const initial = new URLSearchParams(location.search);
if (initial.get("rotation") === "true") fields.rotation.value = "true";
if (initial.get("mode") === "performance") fields.mode.value = "performance";
if (initial.get("split_variants") === "true") fields.split_variants.value = "true";
for (const key of ["family","archetype"]) {
  const name = initial.get(key);
  if (name && name.length <= 160) fields[key].add(new Option(name,name,false,true));
}
busy(true);
initCollection(() => {
  if (lastLimit) load("", lastLimit);
}).then(() => load("", 0));
window.addEventListener("pageshow", event => {
  if (event.persisted) location.reload();
});
