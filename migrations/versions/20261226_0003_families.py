"""Map source labels without rewriting historical submissions."""

import sqlalchemy as sa
from alembic import op

revision = "20261226_0003"
down_revision = "20261225_0002"
branch_labels = None
depends_on = None

# Reviewed against Limitless Play Standard DLR split/combined and the main
# Decks variant selector. Exact names only. Other remains unclassified.
GROUPS = {
    "Dragapult": (
        "Dragapult",
        "Dragapult Alakazam",
        "Dragapult Blaziken",
        "Dragapult Dudunsparce",
        "Dragapult Dusknoir",
        "Dragapult Froslass",
        "Dragapult Zoroark",
        "Dragapult Iron Thorns",
        "Dragapult Toucannon",
    ),
    "Alakazam": ("Alakazam", "Alakazam Dudunsparce", "Alakazam Dusknoir"),
    "Archaludon": ("Archaludon", "Archaludon Dudunsparce", "Archaludon Zoroark"),
    "Festival Lead": ("Festival Lead", "Seaking Festival Lead"),
    "Flareon": ("Flareon", "Flareon Noctowl"),
    "Marnie's Grimmsnarl": ("Marnie's Grimmsnarl", "Grimmsnarl Froslass"),
    "Mega Absol Box": ("Mega Absol Box", "Absol Audino"),
    "Mega Diancie": ("Mega Diancie", "Diancie Dusknoir"),
    "Mega Froslass": ("Mega Froslass", "Froslass Dudunsparce"),
    "Mega Kangaskhan": ("Mega Kangaskhan", "Kangaskhan Bouffalant"),
    "Mega Lopunny": ("Mega Lopunny", "Lopunny Dudunsparce", "Lopunny Dusknoir"),
    "Mega Lucario": ("Mega Lucario", "Lucario Hariyama"),
    "Mega Manectric": ("Mega Manectric", "Manectric Eelektrik"),
    "Mega Sharpedo": ("Mega Sharpedo", "Sharpedo Toxtricity"),
    "Mega Starmie": ("Mega Starmie", "Starmie Dusknoir", "Starmie Froslass"),
    "Ogerpon Meganium": (
        "Ogerpon Meganium",
        "Ogerpon Meganium Arboliva",
        "Ogerpon Meganium Hydrapple",
    ),
    "Okidogi": ("Okidogi", "Okidogi Barbaracle"),
    "Raging Bolt": ("Raging Bolt", "Raging Bolt Ogerpon"),
    "Toxtricity": ("Toxtricity", "Toxtricity Box", "Toxtricity Brute Bonnet"),
    "Bloodmoon Ursaluna": ("Bloodmoon Ursaluna", "Ursaluna Lunatone"),
}
STANDALONE = (
    "Alolan Exeggutor ex",
    "Azumarill",
    "Basic Box",
    "Beedrill",
    "Ceruledge",
    "Cinccino",
    "Crustle",
    "Cynthia's Garchomp",
    "Decidueye",
    "Dhelmise",
    "Doublade",
    "Eelektrik",
    "Ethan's Magcargo",
    "Ethan's Typhlosion",
    "Froslass Munkidori",
    "Galvantula",
    "Gengar",
    "Greninja",
    "Hop's Trevenant",
    "Hop's Zacian",
    "Hydrapple",
    "Hydreigon",
    "Igglybuff",
    "Iono's Bellibolt",
    "Joltik Box",
    "Lillie's Clefairy",
    "Mamoswine",
    "Mega Abomasnow",
    "Mega Camerupt",
    "Mega Chandelure",
    "Mega Charizard X",
    "Mega Charizard Y",
    "Mega Darkrai",
    "Mega Dragonite",
    "Mega Excadrill",
    "Mega Gengar",
    "Mega Golisopod",
    "Mega Greninja",
    "Mega Latias",
    "Mega Malamar",
    "Mega Rayquaza",
    "Mega Venusaur",
    "Mega Zygarde",
    "Metagross",
    "Mew Box",
    "Misty's Gyarados",
    "N's Zoroark",
    "Palafin",
    "Rocket's Honchkrow",
    "Rocket's Mewtwo",
    "Rocket's Porygon-Z",
    "Rocket's Spidops",
    "Scizor",
    "Slaking",
    "Slowking",
    "Steven's Metagross",
    "Talonflame Dusknoir",
    "Terapagos Noctowl",
    "Toucannon",
    "Yanmega",
)


def upgrade():
    families = op.create_table("deck_families", sa.Column("name", sa.String(160), primary_key=True))
    variants = op.create_table(
        "deck_variants",
        sa.Column("source", sa.String(24), primary_key=True),
        sa.Column("format", sa.String(12), primary_key=True),
        sa.Column("label", sa.String(160), primary_key=True),
        sa.Column("family", sa.String(160), sa.ForeignKey("deck_families.name"), nullable=False),
    )
    groups = {**GROUPS, **{name: (name,) for name in STANDALONE}}
    op.bulk_insert(families, [{"name": name} for name in groups])
    op.bulk_insert(
        variants,
        [
            dict(source="limitless", format="STANDARD", label=label, family=name)
            for name, labels in groups.items()
            for label in labels
        ],
    )


def downgrade():
    op.drop_table("deck_variants")
    op.drop_table("deck_families")
