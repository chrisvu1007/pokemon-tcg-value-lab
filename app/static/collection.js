import {cardName,promoScan} from "./preview.js";
const byId = id => document.getElementById(id);
const search = byId("card-query"), choice = byId("card-choice"), qty = byId("card-qty");
const enabled = byId("use-owned"), note = byId("save-note");
let quotes = {}, storageKey, saved = {}, options = [], lookup = new Map(), notify = () => {};

export function inventory() {
  return enabled.checked ? {...saved} : {};
}

function element(tag, text) {
  const el = document.createElement(tag);
  el.textContent = text;
  return el;
}

function thumbnail(item) {
  const {card, code} = item;
  const promo = promoScan(code);
  if (!promo && !card.image_url?.startsWith("https://assets.tcgdex.net/")) return null;
  const [set, number] = code.split("-");
  const url = promo || (/^(me|sv)[a-z0-9.]+$/.test(set) && /^[a-zA-Z0-9]+$/.test(number)
    ? "https://assets.tcgdex.net/en/" + set.slice(0,2) + "/" + set + "/" + number
    : card.image_url);
  const img = new Image();
  img.alt = item.title;
  img.referrerPolicy = "no-referrer";
  img.onerror = () => img.replaceWith(element("small","No art"));
  img.src = /\.(png|webp)$/.test(url) ? url : url + "/low.webp";
  return img;
}

function preview() {
  const match = byId("card-match"), data = lookup.get(choice.value);
  match.replaceChildren();
  if (!data) {
    if (!search.value.trim()) return;
    match.textContent = "No matching print. Search by name and choose the equivalent gameplay card.";
    return;
  }
  const {card} = data;
  const art = thumbnail(data);
  if (art) match.append(art);
  match.append(cardName("Card history",{identity_id:card.id,quantity:1},{}));
  const other = card.prints.filter(p => p.code !== data.code).map(p => p.label);
  match.append(element("span", data.title + (other.length ? " · Also counts as " + other.join(", ") : "")));
}

function normalize(s) {
  return s.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g,"").replace(/[^a-z0-9]/g,"");
}

function filter() {
  const q = normalize(search.value);
  if (!q) {
    choice.replaceChildren(new Option("Search for a card first",""));
    byId("add-card").querySelector("button").disabled = true;
    preview();
    return;
  }
  const matches = options.filter(o => o.terms.some(s => s.includes(q)));
  if (q) matches.sort((a,b) => Number(b.terms.includes(q)) - Number(a.terms.includes(q)));
  choice.replaceChildren(...matches.slice(0,100).map(o => new Option(o.title, o.code)));
  byId("add-card").querySelector("button").disabled = !matches.length;
  preview();
}

function render() {
  const list = byId("owned-items");
  list?.replaceChildren();
  let total = 0, priced = 0, cents = 0;
  for (const [code,n] of Object.entries(saved)) {
    total += n;
    if (!list) continue;
    if (quotes[code] != null) {
      cents += n * Math.round(100*Number(quotes[code]));
      priced += n;
    }
    const name = lookup.get(code).title;
    const row = element("div","");
    row.className = "owned-line";
    const input = document.createElement("input");
    Object.assign(input,{type:"number",min:1,max:9999,value:n,required:true});
    input.setAttribute("aria-label", "Owned copies of " + name);
    input.onchange = () => {
      if (!input.checkValidity()) { input.value = n; return; }
      saved[code] = input.valueAsNumber;
      save();
    };
    const remove = element("button","Remove");
    remove.type = "button";
    remove.className = "outline";
    remove.setAttribute("aria-label","Remove " + name);
    remove.onclick = () => { delete saved[code]; save(); };
    const {card} = lookup.get(code);
    const title = element("span", name);
    title.append(element("small",card.category === "pokemon" ? "Pokémon" :
      card.category === "trainer" ? "Trainer" : "Energy"));
    const picture = element("div","");
    picture.className = "owned-art";
    const img = thumbnail(lookup.get(code));
    if (img) picture.append(img);
    row.append(picture,title,input,remove);
    list.append(row);
  }
  if (total && list) {
    list.prepend(element("p", (priced ? "$"+(cents/100).toFixed(2)+" reference subtotal" :
      "No exact printing quotes") + " · " + priced + " of " + total +
      " copies priced · Unpriced copies excluded."));
  }
  if (!total && list) {
    list.append(element("p","Your collection is empty. Search above to add your first card."));
  }
  byId("owned-count").textContent = total + (total === 1 ? " copy" : " copies");
}

function save() {
  try {
    localStorage.setItem(storageKey,JSON.stringify({saved,enabled:enabled.checked}));
    note.textContent = byId("owned-items") ? "Saved in this browser." : "";
  } catch { note.textContent = "Browser storage unavailable. Changes last until reload."; }
  render();
  notify();
}

export async function initCollection(onChange) {
  notify = onChange;
  const form = byId("add-card");
  if (form) form.onsubmit = e => e.preventDefault();
  try {
    const response = await fetch("/api/v1/collection/cards");
    if (!response.ok) throw Error();
    const {cards,mode,quotes:prices} = await response.json();
    quotes = prices || {};
    storageKey = "tcg-owned-v1-" + mode;
    options = cards.flatMap(card => card.prints.map(({code,label}) => ({
      card, code, title: card.name + " · " + label,
      terms: [card.name,label,code,card.name+" "+label].map(normalize)
    })));
    lookup = new Map(options.map(o => [o.code,o]));
  } catch {
    byId("owned-count").textContent = "Unavailable";
    note.textContent = "Could not load the collection. Prices assume no owned copies.";
    if (form) form.hidden = true;
    enabled.disabled = true;
    return;
  }
  try {
    const stored = JSON.parse(localStorage.getItem(storageKey) || "{}");
    enabled.checked = stored.enabled !== false;
    for (const [code,n] of Object.entries(stored.saved || {})) {
      if (lookup.has(code) && Number.isInteger(n) && n > 0 && n <= 9999) saved[code] = n;
    }
  } catch { note.textContent = "Local collection unavailable."; }
  enabled.onchange = save;
  render();
  if (!form) return;
  search.oninput = filter;
  choice.onchange = preview;
  form.onsubmit = e => {
    e.preventDefault();
    if (!lookup.has(choice.value)) return;
    const n = (saved[choice.value] || 0) + qty.valueAsNumber;
    if (n > 9999) { note.textContent = "Maximum 9,999 copies per printing."; return; }
    saved[choice.value] = n;
    qty.value = 1;
    save();
  };
  filter();
}
