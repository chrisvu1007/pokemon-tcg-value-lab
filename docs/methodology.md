# Methodology

## Cohort and inclusion

The cohort is the set of unique entries with a structurally valid 60-card list in public completed physical-rules PTCG events. The start date is inclusive and the end date exclusive, both in UTC. Format, minimum reported participants, and optional provider archetype further restrict the selection. Dropped entries with valid lists remain eligible and are counted separately. A structural deck check verifies list shape and copy total. Provider legality flags inform reference pricing independently.

For each identity c, N is the number of eligible decks, and n_c is the number containing at least one resolved copy of c. The usage rate is n_c / N and can be a lower bound when mappings are incomplete. Copies across confirmed equivalent printings are summed before participation is counted. Copies per included deck divide total copies by n_c. An empty denominator yields null.

## Match records and placings

For decks containing c with a complete wins/losses/ties record, match win rate is sum(wins) / sum(wins + losses). Ties and record coverage are shown separately. The figure describes match-record association among the included entries. Opponents in the same match can both appear in that aggregation. The measure depends on decklists, events, archetypes, pilots, and matchups in the selected sample.

Top-K places count known entry positions at or above the selected cut among events with at least 2K **reported participants**. The denominator counts eligible included entries with known positions in those same events. This measures placing in the final standings. K defaults to 8 in live mode and 2 in the demo.

## Reference acquisition price and score

The query selects one provider, market, currency, and as-of UTC timestamp. For a printing, it considers the last observed point per eligible variant at or before that time. Both the source timestamp and the observation must fall within the configured freshness window, which defaults to seven days. Ordinary normal copies take priority over standard holo copies of the printing. Reverse, graded, and recognized premium rarities are excluded from the reference selection. Price histories retain available observations independently of reference eligibility.

The price is the least expensive eligible ordinary printing among reviewed equivalent English cards whose available metadata marks them legal in the selected format. A single confirmed printing can use its exact observation. Where legality of a reviewed alternate is unavailable, fallback is restricted to the sole printing mapped in that cohort, if one exists. The API identifies the selected basis and origin. Legality reflects catalog metadata at ingestion. The price estimate excludes tax, fees, and shipping.

~~~text
usage_per_dollar = (100 × n_c / N) / max(reference_price_usd, price_floor_usd)
~~~

The default floor is $0.10. Scores use percentage points of observed deck inclusion per USD. Ranking requires fresh positive prices and minimum deck support. Sort ties use deck support and the stable database identity ID. Price queries can pair an earlier cohort with more recent prices. Query price_as_of to select a historical observation cutoff.

In the synthetic demo, Signal Beacon appears in 12 of 12 valid decks. Its $0.08 observation uses the $0.10 floor for scoring, yielding 1,000 usage points per dollar. The reviewed Prism Courier appears in 8 of 12 decks and has a $0.50 reference, yielding roughly 133.333.

## Costs and history

For each deck, the known subtotal adds copy count multiplied by reference price for entries with an eligible observation. The complete replacement-cost estimate exists only for a valid deck with all 60 copies priced. Archetype medians use complete deck estimates. A partial subtotal and its priced-copy count are displayed separately.

History is a series of observed points per printing, variant, market, condition, and origin. Collection retains the first snapshot of a series each UTC day. Imported history retains provider timestamps. The dashboard charts points and retains missing dates as gaps. A single live collection day produces a snapshot cross-section. Follow-on refreshes can build a time series.

