import snapshot from "./snapshot.js";
import {cardName} from "./preview.js";
const {filters,cohort} = snapshot.recommendations;
const query = document.querySelector("#query"), sort = document.querySelector("#sort");
document.querySelector("#period").textContent = cohort.valid_decks.toLocaleString("en-US") +
  " valid decks · " + filters.start + " through " + new Date(Date.parse(filters.end)-86400000).toISOString().slice(0,10) +
  " · Snapshot " + filters.price_as_of.slice(0,10);
const cards = snapshot["collection/cards"].cards.map(card=>{
  const {stats,price} = snapshot["cards/"+card.id].data;
  const usage = 100 * stats.usage_rate;
  return {...card, usage, decks:stats.decks_with_card, price:price ? Number(price.amount) : null,
    value:price ? usage / Math.max(Number(filters.price_floor_usd),Number(price.amount)) : null};
});
const observed = cards.filter(c=>c.price!=null).length;
const last = cohort.latest_price_observed_at;
if (last) document.querySelector("#period").textContent +=
  " · Latest price observation " + last.slice(0,10) + " · " + observed + " priced cards";
function render(){
  const key = sort.value;
  const rows = cards.filter(c=>c[key]!=null && (c.name+" "+c.code).toLowerCase().includes(query.value.trim().toLowerCase()))
    .sort((a,b)=>b[key]-a[key] || a.name.localeCompare(b.name));
  document.querySelector("#count").textContent = rows.length+" cards · Value uses a $0.10 price floor.";
  const body = document.querySelector("tbody");
  body.replaceChildren();
  for(const c of rows){
    const row = body.insertRow();
    row.insertCell().append(cardName(c.name+" · "+c.code,{identity_id:c.id,quantity:1},filters));
    for(const v of [c.decks,c.usage.toFixed(1)+"%",c.price?.toFixed(2)??"—",c.value?.toFixed(1)??"—"])
      row.insertCell().textContent = v;
  }
}
query.oninput = sort.onchange = render;
render();
