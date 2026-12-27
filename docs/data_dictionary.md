# Data dictionary

Timestamps use UTC. Collector IDs remain strings. Numeric prices use PostgreSQL NUMERIC(12,4) and Python Decimal. Missing data is represented by null. Missing references still count toward deck size. Every dataset belongs to one mode.

| Table | Grain and important fields |
| --- | --- |
| dataset | Singleton mode guard, limited to fixture or live. |
| tournaments | Unique source and source ID. PTCG game, format, start, platform, public event link, completion inference, reported players, quarantined entry count, and acquisition timestamp. |
| entries | One tournament and tournament-local hash. Final position, wins, losses, ties, archetype, dropped status, and eligibility. Null records and placings remain nullable. |
| decks | One entry and source hash, with total, validation status, and fetch time. The database requires 60 copies for a valid status. Missing, malformed, wrong-size, and multi-deck statuses stay visible in counts. |
| deck_items | Unique deck and raw reference. Positive aggregate copies, including unresolved references. |
| source_card_refs | One deterministic reference hash. Original name, set, number, category, language, and optional exact source key. Nullable printing/identity links, status, method, reason, and resolver version. |
| card_sets | One provider set and language, with name and optional release date. |
| card_identities | Stable printing or reviewed group key, display name, category, Basic Energy flag, equivalence method/evidence, and identity version. |
| card_printings | Unique provider card ID and language. Set, local number, linked gameplay identity, type, rarity, observed variants, optional image link, legalities, source and retrieval times. The optional TCGplayer ID is reserved for a reviewed printing crosswalk. |
| price_observations | Unique provider, printing, market, currency, variant, condition, price type, and observed timestamp. Positive price, provider source time, fetch time, provider ID, and snapshot/history origin. Daily snapshots also have a unique UTC-day key per series. |
| ingest_runs | One pipeline or CLI stage execution. Cutoff, timing, mode, checkpoint, counters, sanitized errors, and terminal status. |
| ingest_jobs | One source, stage, and object key. Attempts, retry-after time, checkpoint, last success, and last error. |
| quota_usage | One provider, period type, and UTC period start. Counters cover minute, day, and month. |

Foreign keys connect events, entries, decks, raw references, identities, and printings. Deleting an event cascades to its entries, decks, and items. Unresolved reference status and the nullable identity link are constrained together. Indexes cover the event date and format, raw-reference joins, printing identity, and price time selection.

## Resolution statuses

| Status | Meaning |
| --- | --- |
| exact | Confirmed direct provider ID with matching name and category |
| approved_alias | Reviewed set and collector match confirmed against name and category |
| approved_equivalence | The matching printing belongs to a reviewed gameplay group |
| ambiguous | Multiple candidates or same-name identities |
| unmatched | Missing or unapproved reference, missing catalog printing, or mismatch |

The demo's two same-name Prism Courier cards represent separate gameplay identities. Only f01-001 and f02-007 form a reviewed synthetic reprint group. The live configuration contains no reviewed reprint groups. In live mode, the Basic Energy spelling rule requires a matching set and collector, a verified Energy type, and a specific pair of names for that type. Energy printings remain separate identities.

## Price parity

USD observations from TCGdex represent upstream TCGplayer market fields. JustTCG observations retain their market-estimate type and near-mint condition. An unknown provider timestamp is recorded as null. Retrieval time supplies an observed timestamp and remains distinct from source freshness. Basic Energy is part of deck accounting and is excluded from the default value ranking.

## Deck families and variants

Revision `20261226_0003` adds `deck_families` and `deck_variants`. The latter maps an exact (source, format, label) to one family. The join uses the original `entries.archetype` label and its tournament's source and format. Historical records and new imports share the same lookup. Unreviewed labels stand alone. Blank labels and Other do not qualify for recommendations. A card appearing in a list cannot change the assigned family.

The initial audit checked the 104 observed labels against [Limitless Play Standard](https://play.limitlesstcg.com/decks?format=standard&rotation=2026&set=DLR) and its [combined view](https://play.limitlesstcg.com/decks?format=standard&rotation=2026&set=DLR&combine=true). Where the main [Limitless Decks](https://limitlesstcg.com/decks?variants=true) page explicitly lists a variant, its parent takes precedence. Examples include [Seaking Festival Lead](https://limitlesstcg.com/decks/336) and [Absol Audino](https://limitlesstcg.com/decks/344). The lookup is a reviewed snapshot. Add later corrections in a new migration. Do not infer them from name prefixes.

To audit new unmapped labels, run the following read-only query.

```sql
SELECT t.source, t.format, e.archetype, count(*) AS entries
FROM entries e JOIN tournaments t ON t.id=e.tournament_id
LEFT JOIN deck_variants v ON v.source=t.source AND v.format=t.format AND v.label=e.archetype
WHERE e.eligible AND v.label IS NULL
GROUP BY t.source,t.format,e.archetype ORDER BY entries DESC;
```
