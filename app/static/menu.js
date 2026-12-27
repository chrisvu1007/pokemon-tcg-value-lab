const el = id => document.getElementById(id);
async function get(path) {
  const response = await fetch("/api/v1/" + path);
  if (!response.ok) throw Error();
  return response.json();
}
async function spotlight() {
  let report = await get("rankings/usage?important_only=true&limit=50&price_provider=none");
  if (!report.data.length) {
    report = await get("rankings/usage?limit=50&price_provider=none");
    el("scope").textContent = report.data_mode === "fixture" ? "Synthetic demo" : "Tournament spotlight";
  }
  try {
    const data = JSON.parse(localStorage.getItem("tcg-owned-v1-" + report.data_mode) || "{}");
    const count = Object.values(data.saved || {}).reduce((n,v) => n + (Number.isInteger(v) ? v : 0),0);
    if (count) el("collection-note").textContent = count + (count === 1 ? " copy" : " copies") + " saved in this browser";
  } catch {}
  const cards = report.data.filter(c => c.category === "pokemon").slice(0,5);
  if (!cards.length) throw Error();
  let index = 0;
  const art = new Map();
  function draw() {
    const c = cards[index];
    el("name").textContent = c.display_name;
    el("stat").textContent = "In " + c.decks_with_card + " of " + report.cohort.valid_decks +
      (report.filters.important_only ? " top 16 decks" : " tournament decks");
    el("index").textContent = "0" + (index+1) + " / 0" + cards.length;
    [...el("fan").children].forEach((slot,i) => {
      const card = cards[(index + [-1,1,0][i]+cards.length)%cards.length];
      slot.replaceChildren();
      slot.dataset.id = card.id;
      if (report.data_mode !== "live") return;
      if (!art.has(card.id)) art.set(card.id, get("cards/"+card.id).then(r =>
        r.data.printings.find(p=>p.image_url?.startsWith("https://assets.tcgdex.net/"))?.image_url
      ).catch(()=>null));
      art.get(card.id).then(url => {
        if (!url || slot.dataset.id !== String(card.id)) return;
        const img = new Image();
        img.alt = "";
        img.referrerPolicy = "no-referrer";
        img.onload = () => { if (slot.dataset.id === String(card.id)) slot.replaceChildren(img); };
        img.src = /\.(webp|png)$/.test(url) ? url : url+"/high.webp";
      });
    });
  }
  document.querySelector(".turn").hidden = cards.length < 2;
  document.querySelectorAll(".turn button").forEach((b,i) => b.onclick = () => {
    index = (index + (i ? 1 : -1) + cards.length) % cards.length;
    draw();
  });
  draw();
}
spotlight().catch(()=>{el("stat").textContent="No usage data available.";});
