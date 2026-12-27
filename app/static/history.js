const day = 86400000;
const date = ms => new Date(ms).toISOString().slice(0,10);
const keys = ["printing_id","variant","condition","price_type","origin","provider","market","currency"];

// Compare the last recorded quote of each UTC day within one series.
export function history(records, quote, end) {
  const sorted = [...records].sort((a,b) =>
    Date.parse(b.observed_at)-Date.parse(a.observed_at) || b.id-a.id);
  const series = quote || sorted.find(p => ["normal","holo"].includes(p.variant));
  const daily = new Map();
  for (const p of sorted) {
    if (!series || !keys.every(k=>p[k] === series[k])) continue;
    const d = date(Date.parse(p.observed_at));
    if (d < date(end-60*day) || d > date(end) || daily.has(d)) continue;
    daily.set(d,Number(p.amount));
  }
  const points = [...daily].reverse();
  const changes = [];
  if (points.length) {
    const [latest,amount] = points.at(-1);
    for (const days of [7,30,60]) {
      const base = daily.get(date(Date.parse(latest)-days*day));
      if (base > 0) changes.push({days,percent:100*(amount-base)/base});
    }
  }
  return {series,points,changes};
}
