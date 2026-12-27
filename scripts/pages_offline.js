// Browser-only adapter for exported lists and card profiles.
import snapshot from "./fixture.js";

function rank(report, params, owned) {
  const data = report.data;
  const stock = new Map();
  for (const card of snapshot["collection/cards"].cards) {
    stock.set(card.id,card.prints.reduce((n,p)=>n+(owned[p.code] || 0),0));
  }
  const support = Number(params.get("min_support") || report.filters.min_support);
  const budget = params.has("budget") ? Number(params.get("budget")) : Infinity;
  const value = params.get("mode") !== "performance" || budget !== Infinity;
  const family = params.get("family"), pokemon = params.get("pokemon");
  const lists = data.picks.filter(d => d.submissions >= support && (!family || d.family === family) &&
    (!pokemon || d.items.some(c=>c.category==="pokemon" && c.name===pokemon)));
  for (const d of lists) {
    const left = new Map(stock);
    let known = 0, missing = 0, savings = 0, count = 0, estimate = 0;
    for (const c of d.items) {
      const n = left.get(c.identity_id) || 0;
      c.owned = Math.min(n,c.quantity);
      c.needed = c.quantity - c.owned;
      left.set(c.identity_id,n-c.owned);
      count += c.owned;
      if (c.unit_price == null && c.needed) {
        missing += c.needed;
        estimate += c.estimated_unit_price == null ? NaN : c.needed * Math.round(100*c.estimated_unit_price);
      } else {
        const cents = Math.round(100*c.unit_price);
        known += cents*c.needed;
        savings += cents*c.owned;
      }
    }
    Object.assign(d,{owned_copies:count,priced_copies:60-count-missing,known_subtotal:known/100,
      savings:savings/100,cost:missing ? null : known/100,efficient:false,
      approximate_cost:missing && Number.isFinite(estimate) ? (known+estimate)/100 : null});
  }
  const eligible = lists.filter(d => !value || (d.cost != null && d.cost <= budget));
  eligible.sort((a,b)=>(value ? a.cost-b.cost : 0) || b.list_strength-a.list_strength ||
    b.list_submissions-a.list_submissions || a.deck_id-b.deck_id);
  const picks = eligible.filter((d,i)=>eligible.findIndex(p=>p.family===d.family)===i);
  if (value) for (const d of picks) {
    d.efficient = !picks.some(p=>p.cost<=d.cost && +p.strength>=+d.strength &&
      (p.cost<d.cost || +p.strength>+d.strength));
  }
  picks.sort((a,b)=>Number(b.efficient)-Number(a.efficient) || (value ? a.cost-b.cost : 0) ||
    b.strength-a.strength || a.family.localeCompare(b.family));
  Object.assign(data,{mode:value?"value":"performance", matching_lists:lists.length,
    priced_lists:lists.filter(d=>d.cost!=null).length,eligible_archetypes:picks.length,
    picks:params.has("options_only") ? [] : picks.slice(0,Number(params.get("limit")||5))});
}

export async function demoFetch(url, options={}) {
  const {pathname,searchParams} = new URL(url,location.href);
  const key = pathname.replace(/^\/api\/v1\//,"");
  const data = structuredClone(snapshot[key]);
  if (key.startsWith("cards/") && data && !data.filters) data.filters = snapshot.recommendations.filters;
  if (!data) return new Response(null,{status:404});
  if (key === "recommendations") rank(data,searchParams,JSON.parse(options.body || "{}"));
  if (key.endsWith("/prices")) {
    data.data = data.data.filter(p=>["printing","variant"].every(k=>!searchParams.has(k) ||
      String(p[k==="printing"?"printing_id":k])===searchParams.get(k)));
    data.pagination.total = data.data.length;
  }
  return new Response(JSON.stringify(data),{headers:{"Content-Type":"application/json"}});
}
