from collections import Counter

from app.recommendations import cover_cards


def covers(family, variant, names):
    items = [
        dict(
            name=name,
            identity_id=i,
            quantity=1,
            provider_card_id=str(i),
            image_url=f"https://assets.tcgdex.net/{i}",
            category="pokemon",
        )
        for i, name in enumerate(names)
    ]
    support = Counter({(i, 0): 10 - i for i in range(len(items))})
    pick = dict(family=family, archetype=variant, items=items)
    return [c["display_name"] for c in cover_cards(pick, support, 10)]


def test_named_pokemon_before_common_support():
    assert covers("Dhelmise", "Dhelmise", ["Latias ex", "Dhelmise"]) == ["Dhelmise"]
    assert covers(
        "Dragapult", "Dragapult Dusknoir", ["Meowth ex", "Dreepy", "Dusknoir", "Dragapult ex"]
    ) == ["Dragapult ex", "Dusknoir"]


def test_only_submitted_species_and_generic_fallback():
    assert covers("Basic Box", "Basic Box", ["Latias ex", "Clefairy"]) == ["Latias ex"]
    assert covers("Dragapult", "Dragapult Dusknoir", ["Budew", "Dragapult ex"]) == ["Dragapult ex"]
    assert covers("Mega Lopunny", "Lopunny Dusknoir", ["Mega Lopunny ex", "Dusknoir"]) == [
        "Mega Lopunny ex",
        "Dusknoir",
    ]
