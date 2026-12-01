# Sources and provenance

Contracts and terms were checked November 29, 2026 Pacific time. Provider responses were probed through their documented endpoints. The project includes synthetic fixtures and reviewed mapping references. Live data is collected into a separate local database. [Measured acceptance results](../IMPLEMENTATION_REPORT.md)

## Limitless Play

- Base URL is https://play.limitlesstcg.com/api. The listing probe used game=PTCG, format=STANDARD, limit=50, and page=1. The first page returned 50 records with id, game, format, date, name, organizerId, and players. The adapter uses the same documented parameters for Standard or Expanded. [Tournament API](https://docs.limitlesstcg.com/developer/tournaments) · [Game API](https://docs.limitlesstcg.com/developer/games)
- Public event details expose isPublic, isOnline, platform, and phases. The observed response lacked a completion flag. The default inference requires a public past event at least six hours old, a nonempty final standings list equal to the reported count, and positive placings including first place. Explicit finished status is honored when available. The adapter checks game, format, date, and platform. Limitless Play largely covers community competition, including events played in Pokémon TCG Live. [Developer guide](https://docs.limitlesstcg.com/developer.html)
- Standings provide player keys, placings, a wins/losses/ties record, archetype, optional drop round, and optional decklist. Sample lists had pokemon, trainer, and energy arrays with count, name, number, and set. A player key stays only in memory long enough to derive SHA-256(source, event ID, key). Player names and raw keys are omitted from storage and API responses. Public event links provide provenance. [Privacy policy](https://play.limitlesstcg.com/privacy) · [Terms of service](https://play.limitlesstcg.com/tos)
- The keyless sample advertised 50 calls per 300 seconds. Requests are spaced at 6.1 seconds by default and honor response limits. X-Access-Key supports an optional provider-issued key. Confirm downstream permissions with Limitless before public release. [Authentication](https://docs.limitlesstcg.com/developer.html#authentication) · [Provider contact](https://play.limitlesstcg.com/contact)

## TCGdex

- The English v2 REST API provides set IDs, collector IDs, categories, rarity, variants, release dates, and optional legalities. The checked-in alias table pairs the published Limitless abbreviation with the matching English TCGdex set. Verified numeric padding accepts 20 and 020 only where the set index yields a unique candidate with a matching name and category. Promos preserve literal IDs. [English sets](https://api.tcgdex.net/v2/en/sets) · [Limitless card index](https://limitlesstcg.com/cards) · [Card reference](https://tcgdex.dev/reference/card)
- The preflight confirmed cases such as CRI 20 → me04-020 and TWM 106 → sv06-106. With an exact matching set and collector number, Mega Evolution Energy entries verified names such as Grass Energy and Basic Grass Energy on the same Basic Energy printing. The resolver keeps distinct raw values and applies that spelling rule for eight verified types. Sets without a verified crosswalk, including 30C in the sampled run, are reported as unresolved.
- The tested pricing response included TCGplayer USD marketPrice, updated source time and product IDs by variant. The parser retains normal, holo, and reverse snapshots, with only ordinary normal/holo eligible for rankings. Cardmarket fields remain outside USD analytics. The provider documents printing-assignment limitations. The optional JustTCG crosswalk requires independently reviewed identifiers. [Market fields](https://tcgdex.dev/markets-prices) · [Provider caveats](https://tcgdex.dev/faq)
- The TCGdex database repository carries an MIT license. Upstream trademarks, artwork, prices, and market redistribution have separate considerations. Use price collection privately where permitted. Verify provider permissions before public distribution. [TCGdex license](https://github.com/tcgdex/cards-database/blob/master/LICENSE) · [TCGplayer terms](https://help.tcgplayer.com/hc/en-us/articles/205004918-Terms-of-Service)

## JustTCG and offline behavior

- Optional stable v1 batch lookup uses x-api-key and a reviewed cardId or TCGplayer product ID from config/price_crosswalk.csv. A free key's published limits were 1,000/month, 100/day, 10/minute, and 20 cards per batch. Default local caps are 500/month, 50/day, 5/minute, 20 calls per run, and 20 cards per request. The configured key, quota, and authorization determine actual access. The checked-in crosswalk starts empty. [Stable cards API](https://justtcg.com/docs/api/cards) · [Limits](https://justtcg.com/docs/rate-limits) · [Plans](https://www.justtcg.com/pricing)
- JustTCG history is an opt-in import. It preserves provider timestamps and is separate from locally observed daily snapshots. Provider commercial and distribution terms apply. The adapter was verified with mocked contract responses. [Commercial use](https://www.justtcg.com/docs/commercial-use)
- The demo uses hand-authored records and synthetic prices, with a fixed March 1, 2025 UTC clock. Live mode can operate with PRICE_PROVIDER=none. Empty or stale data is reported without substituting fixture data. The deprecated pokemontcg.io API is outside the active path. [Deprecation notice](https://docs.pokemontcg.io/getting-started/rate-limits/)

## Mapping file format

| File | Review requirements |
| --- | --- |
| config/set_aliases.csv | Source, source set, language, provider set, explicit numeric padding policy, and verification links |
| config/card_equivalences.csv | Provider, provider card ID, language, group key, and evidence that the printings have identical gameplay |
| config/price_crosswalk.csv | TCGdex provider ID, exactly one JustTCG ID or TCGplayer product ID, and evidence for that printing |

Review unresolved rows with tcg resolve export-unmatched. Run tcg resolve cards after changing existing rules. A newly approved set alias can require tcg ingest catalog before the resolver has the printing metadata.

