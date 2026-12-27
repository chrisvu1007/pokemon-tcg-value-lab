const day = 86400000;
const usd = n => "$" + Number(n).toFixed(2);
const percent = n => n == null ? "—" : (100 * n).toFixed(1) + "%";
const date = ms => new Date(ms).toISOString().slice(0, 10);
const cache = new Map();
let active, timer, pending;

function element(tag, text, cls) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}

const panel = element("aside", null, "card-preview");
panel.id = "card-preview";
panel.popover = "manual";
panel.setAttribute("role", "tooltip");

function close() {
  clearTimeout(timer);
  pending?.abort();
  active?.removeAttribute("aria-describedby");
  active = null;
  if (panel.matches(":popover-open")) panel.hidePopover();
}

function position() {
  if (!active || !active.isConnected) return close();
  const r = active.getBoundingClientRect();
  const w = panel.offsetWidth, h = panel.offsetHeight;
  let x = r.right + 12, y = r.top - h / 2;
  if (x + w > innerWidth - 10) x = r.left - w - 12;
  if (x < 10) {
    x = (innerWidth - w) / 2;
    y = r.bottom + h + 16 < innerHeight ? r.bottom + 6 : r.top - h - 6;
  }
  panel.style.left = Math.max(10, x) + "px";
  panel.style.top = Math.max(10, Math.min(y, innerHeight - h - 10)) + "px";
}

function leave() {
  clearTimeout(timer);
  timer = setTimeout(close, 160);
}
panel.onpointerenter = () => clearTimeout(timer);
panel.onpointerleave = leave;
document.addEventListener("keydown", e => {
  if (active && e.key === "Escape") { e.preventDefault(); close(); }
}, true);
document.addEventListener("pointerdown", e => {
  if (!panel.contains(e.target) && e.target !== active) close();
}, true);
document.addEventListener("scroll", e => {
  if (!active || e.target === panel) return;
  const r = active.getBoundingClientRect();
  if (r.bottom <= 0 || r.top >= innerHeight) close();
  else position();
}, true);
document.addEventListener("close", close, true);
window.addEventListener("resize", () => { if (active) position(); });

async function get(url, signal) {
  if (cache.has(url)) return cache.get(url);
  const response = await fetch(url, {signal});
  if (!response.ok) throw Error("Unavailable");
  const result = await response.json();
  if (cache.size >= 160) cache.delete(cache.keys().next().value);
  cache.set(url, result);
  return result;
}

// Keep only the last observation of each UTC day for one comparable series.
function graph(box, records, quote, end) {
  const series = quote || records.find(p => ["normal","holo"].includes(p.variant));
  const daily = new Map();
  for (const p of records) {
    if (!series || !["printing_id","variant","condition","price_type","origin"].every(k => p[k] === series[k])) continue;
    const d = p.observed_at.slice(0,10);
    if (!daily.has(d)) daily.set(d, Number(p.amount));
  }
  const points = [...daily].reverse();
  box.replaceChildren(element("strong", "60-day price history · USD"));
  if (!points.length) return box.append(element("div", "No price observations in this period."));
  box.append(element("div", series.provider_card_id + " · " + series.variant));
  const values = points.map(p => p[1]), low = Math.min(...values), high = Math.max(...values);
  const plot = element("canvas");
  plot.width = 760; plot.height = 178;
  plot.setAttribute("role","img");
  plot.setAttribute("aria-label", points.map(([d,v]) => d + " " + usd(v)).join(", "));
  const ctx = plot.getContext("2d");
  ctx.scale(2,2);
  ctx.font = "12px Segoe UI, sans-serif";
  ctx.fillStyle = "#56685f";
  for (const [v,y] of high === low ? [[low,35]] : [[high,10],[low,60]]) {
    ctx.fillText(usd(v), 0, y+4);
    ctx.fillRect(58,y,314,0.5);
  }
  ctx.fillText(date(end-59*day).slice(5),58,83);
  ctx.fillText(date(end).slice(5),337,83);
  ctx.fillStyle = ctx.strokeStyle = "#12624f";
  ctx.lineWidth = 2;
  let last;
  for (const [d,v] of points) {
    const t = Date.parse(d), x = 372 - (end-t)*314/(59*day);
    const y = high === low ? 35 : 10 + 50*(high-v)/(high-low);
    if (last && t-last.t === day) {
      ctx.beginPath(); ctx.moveTo(last.x,last.y); ctx.lineTo(x,y); ctx.stroke();
    }
    ctx.beginPath(); ctx.arc(x,y,3,0,Math.PI*2); ctx.fill();
    last = {x,y,t};
  }
  box.append(plot, element("div", points.length === 1
    ? "Only one day recorded (" + points[0][0] + "). No trend yet."
    : points.length + " days observed · " + usd(values[0]) + " → " + usd(values.at(-1))));
}

async function show(button, card, filters) {
  clearTimeout(timer);
  if (active === button) return;
  close();
  active = button;
  pending = new AbortController();
  const {signal} = pending;
  button.setAttribute("aria-describedby",panel.id);
  (button.closest("dialog") || document.body).append(panel);
  panel.replaceChildren(element("strong",button.textContent), element("div","Loading card…"));
  panel.showPopover();
  position();
  if (!card.identity_id) {
    panel.lastChild.textContent = "Unmapped card · image, stats and price unavailable.";
    return;
  }
  const url = "/api/v1/cards/" + card.identity_id;
  const params = new URLSearchParams();
  for (const k of ["start","end","format","family","archetype","min_event_players","important_only","price_as_of","price_provider"]) {
    if (filters[k] != null) params.set(k,filters[k]);
  }
  const history = element("div","Loading price history…","preview-chart");
  try {
    const {data, data_mode} = await get(url + "?" + params, signal);
    if (signal.aborted) return;
    const p = data.printings.find(p => p.id === card.printing_id) || data.printings[0];
    const image = element("div","Image unavailable","preview-art");
    const art = p?.image_url || data.printings.find(item => item.image_url)?.image_url;
    if (data_mode === "live" && art?.startsWith("https://assets.tcgdex.net/")) {
      const img = new Image();
      img.alt = p.name;
      img.referrerPolicy = "no-referrer";
      img.onload = () => {
        image.replaceChildren(img);
        if (!p.image_url) image.append(element("small","Equivalent printing"));
      };
      img.src = /\.(webp|png)$/.test(art) ? art : art + "/high.webp";
    }
    const info = element("div"), s = data.stats, q = data.price;
    info.append(element("strong",button.textContent), element("div",[p?.set_name,p?.local_number,p?.rarity].filter(Boolean).join(" · ")),
      element("b",q ? usd(q.amount) + " each" : card.estimated_unit_price != null
        ? "Est. " + usd(card.estimated_unit_price) + " each" : "No fresh price"),
      element("div", card.owned ? card.owned + " owned · " + card.needed + " to buy" +
        (q || !card.needed ? " · " + usd((q?.amount ?? 0) * card.needed) : "") :
        q ? usd(q.amount * card.quantity) + " for " + card.quantity + " · " + q.provider_card_id : ""),
      element("div",s.decks_with_card + " decks · " + percent(s.usage_rate) + " usage"),
      element("div",percent(s.match_win_rate) + " match win rate"));
    panel.replaceChildren(image,info,history);
    position();
    if (filters.price_provider === "none") { history.textContent = "Pricing disabled."; return; }
    const end = Date.parse(filters.price_as_of.slice(0,10));
    params.set("start",date(end-59*day));
    params.set("end",date(end+day));
    params.set("limit",100);
    if (q || p) params.set("printing",q?.printing_id ?? p.id);
    if (q) params.set("variant",q.variant);
    const records = [];
    let page;
    do {
      params.set("offset",records.length);
      page = await get(url + "/prices?" + params,signal);
      if (signal.aborted) return;
      records.push(...page.data);
    } while (page.data.length && records.length < page.pagination.total);
    graph(history,records,q,end);
    position();
  } catch {
    if (!signal.aborted) (history.isConnected ? history : panel.lastChild).textContent =
      history.isConnected ? "Price history unavailable." : "Card details unavailable.";
  }
}

export function cardName(name, card, filters) {
  const button = element("button",name,"preview-name");
  button.type = "button";
  const open = () => show(button,card,filters);
  button.onpointerenter = e => {
    if (e.pointerType !== "touch") { clearTimeout(timer); timer = setTimeout(open,120); }
  };
  button.onpointerleave = e => { if (e.pointerType !== "touch") leave(); };
  button.onfocus = button.onclick = open;
  button.onblur = leave;
  return button;
}
