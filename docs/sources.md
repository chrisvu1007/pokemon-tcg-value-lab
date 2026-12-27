# Sources and provenance

Contracts and terms were checked November 29, 2026 Pacific time. Provider responses were probed through their documented endpoints. The project includes synthetic fixtures and reviewed mapping references. Live data is collected into a separate local database. [Measured acceptance results](../IMPLEMENTATION_REPORT.md)

## Limitless Play

- Base URL is https://play.limitlesstcg.com/api. The listing probe used game=PTCG, format=STANDARD, limit=50, and page=1. The first page returned 50 records with id, game, format, date, name, organizerId, and players. The adapter uses the same documented parameters for Standard or Expanded. [Tournament API](https://docs.limitlesstcg.com/developer/tournaments) · [Game API](https://docs.limitlesstcg.com/developer/games)
- Public event details expose isPublic, isOnline, platform, and phases. The observed response lacked a completion flag. The default inference requires a public past event at least six hours old, a nonempty final standings list equal to the reported count, and positive placings including first place. Explicit finished status is honored when available. The adapter checks game, format, date, and platform. Limitless Play largely covers community competition, including events played in Pokémon TCG Live. [Developer guide](https://docs.limitlesstcg.com/developer.html)
- Standings provide player keys, placings, a wins/losses/ties record, archetype, optional drop round, and optional decklist. Sample lists had pokemon, trainer, and energy arrays with count, name, number, and set. A player key stays only in memory long enough to derive SHA-256(source, event ID, key). Player names and raw keys are omitted from storage and API responses. Public event links provide provenance. [Privacy policy](https://play.limitlesstcg.com/privacy) · [Terms of service](https://play.limitlesstcg.com/tos)
- The keyless sample advertised 50 calls per 300 seconds. Requests are spaced at 6.1 seconds by default and honor response limits. X-Access-Key supports an optional provider-issued key. Confirm downstream permissions with Limitless before public release. [Authentication](https://docs.limitlesstcg.com/developer.html#authentication) · [Provider contact](https://play.limitlesstcg.com/contact)

## Collection matching

The offline index in config/owned_prints.json groups English print IDs for ownership only. It supplements existing reviewed reprints. It never changes market history, legal status or tournament identity. The collection picker only offers groups with a local catalog printing. Artwork is a reference example.

To reproduce the index, put English set files from [Pokémon TCG data](https://github.com/PokemonTCG/pokemon-tcg-data/tree/master/cards/en) in .local/print-sets and the [English TCGdex index](https://api.tcgdex.net/v2/en/cards) in .local/collection-index.json. Run python scripts/build_owned_prints.py. It cross-checks set, number and name, then compares rules, abilities, attacks and gameplay stats across the supported sets. It ignores artwork, rarity and repeated Tera rule labels. Missing fields, alternate wording or unsupported sets can leave equivalent cards separate. Check legality for the target event.

## Championship sample

The private importer uses the [Limitless event index](https://limitlesstcg.com/tournaments), the published lists for places 1 through 16, and linked [Limitless Labs Masters standings](https://labs.limitlesstcg.com/). The index date is the source's event date and can differ from the local start date. The reviewed IDs in app/championships.py cover the 2026 World Championships through the December Las Vegas Regional. The championship designation comes from reviewing those events, never from matching a name or size alone. The 256-player minimum is a project choice.

The finder sends `important_only=true` for official in-person Masters Standard World, International, Regional and Special Championships. Defaults are 180 days and three submissions per family. The unfiltered finder uses the usual rolling window. A shared list URL can represent several different finishing positions. Usage, family evidence and win rates cover only sampled finishers. Match records are left unknown unless name and rank agree across sources. Finalists are highly selected, so avoid interpreting their results as field-wide win rates. List coverage describes the imported sample, not everyone in attendance.

Japanese events use a separate japan_tournaments index for their release calendar. These are event summaries only. No Japanese results enter the other sample. Event location determines this separation, regardless of player nationality.

Run `python scripts/collect_championships.py` from the project root to populate .local/championships. It reuses complete samples. After database migration, mount this directory read-only at /input in the private bootstrap container and run `python -m app.championships`. The transaction verifies the reviewed identifiers and full top 16, then resolves cached card references. Run the catalog stage for new references. This manual import is separate from scheduled community collection. Review new events and update both ID lists before expanding the sample.

## TCGdex

- The English v2 REST API provides set IDs, collector IDs, categories, rarity, variants, release dates, and optional legalities. The checked-in alias table pairs the published Limitless abbreviation with the matching English TCGdex set. Verified numeric padding accepts 20 and 020 only where the set index yields a unique candidate with a matching name and category. The SVP promo set keeps literal IDs. The English MEP set uses decimal padding as verified against [Limitless 52](https://limitlesstcg.com/cards/MEP/52), [Limitless 86](https://limitlesstcg.com/cards/MEP/86) and the [TCGdex MEP index](https://api.tcgdex.net/v2/en/sets/mep). Alphanumeric identifiers retain their digits and punctuation. [English sets](https://api.tcgdex.net/v2/en/sets) · [Limitless card index](https://limitlesstcg.com/cards) · [Card reference](https://tcgdex.dev/reference/card)
- The preflight confirmed cases such as CRI 20 → me04-020 and TWM 106 → sv06-106. With an exact matching set and collector number, Mega Evolution Energy entries verified names such as Grass Energy and Basic Grass Energy on the same Basic Energy printing. The resolver keeps distinct raw values and applies that spelling rule for eight verified types. The English [Limitless 30C](https://limitlesstcg.com/cards/30C) set maps to the [TCGdex 30th Celebration index](https://api.tcgdex.net/v2/en/sets/30th). Classic Collection has a separate set ID. Unknown sets remain unresolved.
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

