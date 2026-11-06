"""
@module: test_card_legality

The rule that turns what the card APIs say into the cards a format refuses:
Pokémon by regulation mark (with the reprint of Trainers and Energies),
Magic by status and restricted copy, Yu-Gi-Oh! by banlist and copies.
"""

from unittest import TestCase

from application.domain.enums.card_format import CardFormat
from application.domain.enums.card_game import CardGame
from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.card import Card
from application.domain.models.card_legality import (
    MagicCard,
    OutOfFormatCard,
    PokemonPrinting,
    YugiohCard,
    digimon_out_of_format,
    format_key,
    magic_out_of_format,
    pokemon_names_to_reprint,
    pokemon_out_of_format,
    yugioh_out_of_format,
)
from application.domain.models.decklist import DecklistCard

STANDARD = CardFormat.POKEMON_STANDARD
EXPANDED = CardFormat.POKEMON_EXPANDED


def _card(api_id: str, name: str = "Card", qty: int = 1, section="main") -> DecklistCard:
    """A card of the deck."""
    return DecklistCard(
        api_id=api_id,
        name=name,
        image_url="https://x.test/a.jpg",
        section=DecklistSection(section),
        qty=qty,
    )


def _printing(
    api_id, name, category="Pokemon", *, mark=None, standard=True, expanded=True, energy=None
):
    """What TCGdex says of a printing."""
    return PokemonPrinting(
        api_id=api_id,
        name=name,
        category=category,
        mark=mark,
        energy_type=energy,
        legal={"standard": standard, "expanded": expanded},
    )


class TestFormatKey(TestCase):
    """The name an API gives a format"""

    def test_it_drops_the_game_prefix(self):
        """magic_standard is standard, pokemon_expanded is expanded"""
        self.assertEqual(format_key(CardFormat.MAGIC_STANDARD), "standard")
        self.assertEqual(format_key(CardFormat.MAGIC_COMMANDER), "commander")
        self.assertEqual(format_key(CardFormat.POKEMON_EXPANDED), "expanded")
        self.assertEqual(format_key(CardFormat.YUGIOH_ADVANCED), "advanced")


class TestOutOfFormatCard(TestCase):
    """The card as the 409 carries it"""

    def test_only_what_the_card_has(self):
        """mark and allowed ride along only when set"""
        self.assertEqual(
            OutOfFormatCard(api_id="1", name="A", reason="banned").as_details(),
            {"apiId": "1", "name": "A", "reason": "banned"},
        )
        self.assertEqual(
            OutOfFormatCard(api_id="1", name="A", reason="regulation_mark", mark="G").as_details(),
            {"apiId": "1", "name": "A", "reason": "regulation_mark", "mark": "G"},
        )
        self.assertEqual(
            OutOfFormatCard(
                api_id="1", name="A", reason="over_copy_limit", allowed=1
            ).as_details(),
            {"apiId": "1", "name": "A", "reason": "over_copy_limit", "allowed": 1},
        )

    def test_an_old_card_has_a_null_mark_that_is_left_out(self):
        """No mark on the printing: the key is absent, not null"""
        details = OutOfFormatCard(api_id="1", name="A", reason="regulation_mark").as_details()

        self.assertNotIn("mark", details)

    def test_an_allowed_of_zero_would_still_be_said(self):
        """0 is a ceiling too: it is not dropped as falsy"""
        details = OutOfFormatCard(api_id="1", name="A", reason="x", allowed=0).as_details()

        self.assertEqual(details["allowed"], 0)


class TestPokemon(TestCase):
    """Pokémon: the printing for a Pokémon, the name for a Trainer and an Energy"""

    PIKACHU_G = _printing("svp-101", "Pikachu", mark="G", standard=False)
    DREEPY_H = _printing("sv06-128", "Dreepy", mark="H")
    ULTRA_BALL_G = _printing("sv01-196", "Ultra Ball", "Trainer", mark="G", standard=False)
    FIRE_ENERGY = _printing("mee-002", "Fire Energy", "Energy", energy="Normal")
    FAIRY_ENERGY = _printing(
        "sm1-172", "Fairy Energy", "Energy", standard=False, energy="Normal"
    )
    DOUBLE_TURBO = _printing(
        "sv05-151", "Double Turbo Energy", "Energy", mark="G", standard=False, energy="Special"
    )

    def _printings(self, *printings) -> dict:
        return {printing.api_id: printing for printing in printings}

    def test_a_pokemon_outside_standard_is_refused_with_its_mark(self):
        """Pikachu SVP 101 is mark G: out, reason regulation_mark, mark G"""
        refused = pokemon_out_of_format(
            [_card("svp-101", "Pikachu"), _card("sv06-128", "Dreepy")],
            self._printings(self.PIKACHU_G, self.DREEPY_H),
            set(),
            STANDARD,
        )

        self.assertEqual(
            refused,
            [OutOfFormatCard(api_id="svp-101", name="Pikachu", reason="regulation_mark", mark="G")],
        )

    def test_the_refusal_names_the_card_as_the_deck_shows_it(self):
        """The deck may show the Portuguese name: the answer keeps it, not the English one"""
        refused = pokemon_out_of_format(
            [_card("svp-101", "Pikachu (promo)")],
            self._printings(self.PIKACHU_G),
            set(),
            STANDARD,
        )

        self.assertEqual(refused[0].name, "Pikachu (promo)")

    def test_the_same_pokemon_is_legal_in_expanded(self):
        """legal.expanded is True for the printing"""
        self.assertEqual(
            pokemon_out_of_format(
                [_card("svp-101", "Pikachu")], self._printings(self.PIKACHU_G), set(), EXPANDED
            ),
            [],
        )

    def test_a_pokemon_is_not_saved_by_a_reprint_of_its_name(self):
        """Only Trainers and Energies go by the name: a legal Pikachu elsewhere
        does not make this printing legal"""
        refused = pokemon_out_of_format(
            [_card("svp-101", "Pikachu")],
            self._printings(self.PIKACHU_G),
            {"pikachu"},
            STANDARD,
        )

        self.assertEqual([card.api_id for card in refused], ["svp-101"])

    def test_a_trainer_is_legal_by_a_reprint_of_the_same_name(self):
        """Ultra Ball mark G is out as printed, in by the legal reprint"""
        cards = [_card("sv01-196", "Ultra Ball")]
        printings = self._printings(self.ULTRA_BALL_G)

        self.assertEqual(pokemon_out_of_format(cards, printings, {"ultra ball"}, STANDARD), [])
        self.assertEqual(
            [c.reason for c in pokemon_out_of_format(cards, printings, set(), STANDARD)],
            ["regulation_mark"],
        )

    def test_the_reprint_is_asked_for_in_the_english_name_of_the_card(self):
        """The name the deck shows may be Portuguese: the English one comes from the printing"""
        self.assertEqual(
            pokemon_out_of_format(
                [_card("sv01-196", "Ultra Bola")],
                self._printings(self.ULTRA_BALL_G),
                {"ultra ball"},
                STANDARD,
            ),
            [],
        )

    def test_a_basic_energy_is_always_legal(self):
        """Fairy Energy is no longer in Standard, and being basic it passes anyway"""
        self.assertEqual(
            pokemon_out_of_format(
                [_card("sm1-172", "Fairy Energy"), _card("mee-002", "Fire Energy")],
                self._printings(self.FAIRY_ENERGY, self.FIRE_ENERGY),
                set(),
                STANDARD,
            ),
            [],
        )

    def test_a_special_energy_goes_by_the_name_like_a_trainer(self):
        """Not basic: refused unless a printing of the name is legal"""
        cards = [_card("sv05-151", "Double Turbo Energy")]
        printings = self._printings(self.DOUBLE_TURBO)

        self.assertEqual(len(pokemon_out_of_format(cards, printings, set(), STANDARD)), 1)
        legal_names = {"double turbo energy"}

        self.assertEqual(pokemon_out_of_format(cards, printings, legal_names, STANDARD), [])

    def test_a_card_the_api_does_not_know_is_refused_as_unknown(self):
        """A made-up id is no way around the check"""
        refused = pokemon_out_of_format([_card("zzz-1", "Made Up")], {}, set(), STANDARD)

        self.assertEqual(
            refused, [OutOfFormatCard(api_id="zzz-1", name="Made Up", reason="unknown_card")]
        )

    def test_every_card_out_is_listed_once_each_in_the_order_of_the_deck(self):
        """All of them, not the first; a card in two sections counts once"""
        refused = pokemon_out_of_format(
            [
                _card("sv01-196", "Ultra Ball"),
                _card("svp-101", "Pikachu"),
                _card("sv01-196", "Ultra Ball", section="side"),
                _card("zzz-1", "Made Up"),
            ],
            self._printings(self.ULTRA_BALL_G, self.PIKACHU_G),
            set(),
            STANDARD,
        )

        self.assertEqual([card.api_id for card in refused], ["sv01-196", "svp-101", "zzz-1"])

    def test_a_printing_with_no_mark_has_a_null_mark(self):
        """An old card out of Standard: reason regulation_mark, no mark"""
        old = _printing("base1-1", "Alakazam", mark=None, standard=False)

        refused = pokemon_out_of_format(
            [_card("base1-1", "Alakazam")], {"base1-1": old}, set(), STANDARD
        )

        self.assertEqual(refused[0].mark, None)
        self.assertEqual(refused[0].reason, "regulation_mark")

    def test_a_format_the_printing_has_no_flag_for_is_not_legal(self):
        """A missing flag is a no, never a pass"""
        bare = PokemonPrinting(api_id="a-1", name="A", category="Pokemon")

        self.assertFalse(bare.is_legal("standard"))

    def test_names_to_reprint_are_the_trainers_and_energies_not_legal_as_printed(self):
        """Pokémon, legal cards and basic energies are not asked about; each name once"""
        names = pokemon_names_to_reprint(
            [
                _card("svp-101"),
                _card("sv06-128"),
                _card("sv01-196"),
                _card("sv01-196", section="side"),
                _card("sm1-172"),
                _card("sv05-151"),
                _card("zzz-1"),
            ],
            self._printings(
                self.PIKACHU_G,
                self.DREEPY_H,
                self.ULTRA_BALL_G,
                self.FAIRY_ENERGY,
                self.DOUBLE_TURBO,
            ),
            STANDARD,
        )

        self.assertEqual(names, ["Double Turbo Energy", "Ultra Ball"])


class TestMagic(TestCase):
    """Magic: the status of the format, and one copy of a restricted card"""

    BOLT = MagicCard(api_id="b", name="Lightning Bolt", legalities={"modern": "legal"})
    OKO = MagicCard(
        api_id="o",
        name="Oko, Thief of Crowns",
        legalities={"modern": "banned", "standard": "not_legal"},
    )

    def _found(self, *cards) -> dict:
        return {card.api_id: card for card in cards}

    def test_a_banned_card_is_refused_as_banned(self):
        """Oko in Modern: reason banned"""
        refused = magic_out_of_format(
            [_card("b", "Lightning Bolt", 4), _card("o", "Oko")],
            self._found(self.BOLT, self.OKO),
            CardFormat.MAGIC_MODERN,
        )

        self.assertEqual(refused, [OutOfFormatCard(api_id="o", name="Oko", reason="banned")])

    def test_a_card_not_in_the_format_is_refused_as_not_legal(self):
        """Lightning Bolt has no standard status: not_legal; Oko is not_legal in Standard"""
        refused = magic_out_of_format(
            [_card("b", "Bolt"), _card("o", "Oko")],
            self._found(self.BOLT, self.OKO),
            CardFormat.MAGIC_STANDARD,
        )

        self.assertEqual(
            [(c.api_id, c.reason) for c in refused], [("b", "not_legal"), ("o", "not_legal")]
        )

    def test_a_restricted_card_takes_one_copy(self):
        """Two copies of a restricted card: over_copy_limit, allowed 1; one is fine"""
        # MAGIC_LEGACY reads the legacy status; the cards here carry it as restricted.
        sol = MagicCard(api_id="s", name="Sol Ring", legalities={"legacy": "restricted"})

        self.assertEqual(
            magic_out_of_format(
                [_card("s", "Sol Ring", 1)], self._found(sol), CardFormat.MAGIC_LEGACY
            ),
            [],
        )
        self.assertEqual(
            magic_out_of_format(
                [_card("s", "Sol Ring", 2)], self._found(sol), CardFormat.MAGIC_LEGACY
            ),
            [OutOfFormatCard(api_id="s", name="Sol Ring", reason="over_copy_limit", allowed=1)],
        )

    def test_the_copies_of_a_restricted_card_add_over_sections_and_printings(self):
        """One in the Main and one in the Side, or two printings of the same
        English name, are two copies"""
        a = MagicCard(api_id="a", name="Sol Ring", legalities={"legacy": "restricted"})
        b = MagicCard(api_id="b", name="Sol Ring", legalities={"legacy": "restricted"})

        by_section = magic_out_of_format(
            [_card("a", "Sol Ring"), _card("a", "Sol Ring", section="side")],
            self._found(a),
            CardFormat.MAGIC_LEGACY,
        )
        by_printing = magic_out_of_format(
            [_card("a", "Sol Ring"), _card("b", "Sol Ring")],
            self._found(a, b),
            CardFormat.MAGIC_LEGACY,
        )

        self.assertEqual([c.reason for c in by_section], ["over_copy_limit"])
        self.assertEqual([c.api_id for c in by_printing], ["a"])

    def test_a_legal_card_takes_any_number_of_copies(self):
        """Only restricted is capped here; singleton is not this task"""
        self.assertEqual(
            magic_out_of_format(
                [_card("b", "Bolt", 60)], self._found(self.BOLT), CardFormat.MAGIC_MODERN
            ),
            [],
        )

    def test_an_unknown_card_is_refused(self):
        """Scryfall had no card of that id"""
        refused = magic_out_of_format([_card("x", "Made Up")], {}, CardFormat.MAGIC_MODERN)

        self.assertEqual(refused[0].reason, "unknown_card")

    def test_a_status_the_rule_does_not_know_is_not_legal(self):
        """Anything but legal or restricted keeps the card out"""
        odd = MagicCard(api_id="z", name="Z", legalities={"modern": "suspended"})

        refused = magic_out_of_format([_card("z", "Z")], self._found(odd), CardFormat.MAGIC_MODERN)

        self.assertEqual(refused[0].reason, "not_legal")

    def test_a_card_out_in_two_sections_is_listed_once(self):
        """Oko in the Main and the Side: one entry"""
        refused = magic_out_of_format(
            [_card("o", "Oko"), _card("o", "Oko", section="side")],
            self._found(self.OKO),
            CardFormat.MAGIC_MODERN,
        )

        self.assertEqual(len(refused), 1)


class TestYugioh(TestCase):
    """Yu-Gi-Oh!: Forbidden is out, Limited takes 1, Semi-Limited 2, over the whole deck"""

    POT = YugiohCard(api_id="55144522", name="Pot of Greed", ban_tcg="Forbidden")
    MONSTER_REBORN = YugiohCard(api_id="83764719", name="Monster Reborn", ban_tcg="Limited")
    SEMI = YugiohCard(api_id="33760966", name="Dracotail Arthalion", ban_tcg="Semi-Limited")
    BLUE_EYES = YugiohCard(api_id="89631139", name="Blue-Eyes White Dragon")

    def _found(self, *cards) -> dict:
        return {card.api_id: card for card in cards}

    def test_a_forbidden_card_is_refused_as_banned(self):
        """Pot of Greed"""
        refused = yugioh_out_of_format(
            [_card("55144522", "Pot of Greed", 1), _card("89631139", "Blue-Eyes", 3)],
            self._found(self.POT, self.BLUE_EYES),
        )

        self.assertEqual(
            refused, [OutOfFormatCard(api_id="55144522", name="Pot of Greed", reason="banned")]
        )

    def test_a_limited_card_takes_one_copy_and_a_semi_limited_two(self):
        """The ceiling is said in `allowed`"""
        found = self._found(self.MONSTER_REBORN, self.SEMI)

        self.assertEqual(
            yugioh_out_of_format(
                [_card("83764719", "Monster Reborn", 1), _card("33760966", "A", 2)], found
            ),
            [],
        )
        self.assertEqual(
            yugioh_out_of_format(
                [_card("83764719", "Monster Reborn", 2), _card("33760966", "A", 3)], found
            ),
            [
                OutOfFormatCard(
                    api_id="83764719", name="Monster Reborn", reason="over_copy_limit", allowed=1
                ),
                OutOfFormatCard(api_id="33760966", name="A", reason="over_copy_limit", allowed=2),
            ],
        )

    def test_the_copies_add_over_main_extra_and_side(self):
        """One in the Main and one in the Side of a Limited card is two"""
        refused = yugioh_out_of_format(
            [
                _card("83764719", "Monster Reborn", 1),
                _card("83764719", "Monster Reborn", 1, "side"),
            ],
            self._found(self.MONSTER_REBORN),
        )

        self.assertEqual([c.reason for c in refused], ["over_copy_limit"])

    def test_two_artworks_of_one_card_are_the_same_card(self):
        """The alternate artwork id answers the same card: the copies add"""
        found = {"83764719": self.MONSTER_REBORN, "83764720": self.MONSTER_REBORN}

        refused = yugioh_out_of_format(
            [_card("83764719", "Monster Reborn"), _card("83764720", "Monster Reborn")], found
        )

        self.assertEqual([c.api_id for c in refused], ["83764719"])

    def test_a_card_with_no_banlist_entry_takes_any_number(self):
        """Blue-Eyes x3, nothing said"""
        self.assertEqual(
            yugioh_out_of_format([_card("89631139", "Blue-Eyes", 3)], self._found(self.BLUE_EYES)),
            [],
        )

    def test_an_unknown_card_is_refused(self):
        """YGOPRODeck had no card of that id"""
        self.assertEqual(
            yugioh_out_of_format([_card("1", "Made Up")], {})[0].reason, "unknown_card"
        )


def _digimon(api_id: str, card_type: str) -> Card:
    """What digimoncard.io says of a card."""
    return Card(
        game=CardGame.DIGIMON,
        api_id=api_id,
        name=api_id,
        image_url="https://images.digimoncard.io/x.jpg",
        type=card_type,
        set_name="BT1",
    )


class TestDigimon(TestCase):
    """The Digi-Eggs stay in the Digi-Egg Deck, and a card number takes four copies"""

    FOUND = {
        "BT1-010": _digimon("BT1-010", "Digimon"),
        "BT1-001": _digimon("BT1-001", "Digi-Egg"),
    }

    def test_a_clean_deck_is_not_refused(self):
        """Digimon in the Main, Digi-Egg in the EXTRA, four copies each"""
        deck = [_card("BT1-010", qty=4), _card("BT1-001", qty=4, section="extra")]

        self.assertEqual(digimon_out_of_format(deck, self.FOUND), [])

    def test_a_digi_egg_in_the_main_is_refused(self):
        """digi_egg_in_main, with the id and the name"""
        refused = digimon_out_of_format([_card("BT1-001", "Yokomon", 2)], self.FOUND)

        self.assertEqual(
            [(c.api_id, c.name, c.reason) for c in refused],
            [("BT1-001", "Yokomon", "digi_egg_in_main")],
        )

    def test_a_card_that_is_not_a_digi_egg_in_the_extra_is_refused(self):
        """not_digi_egg_in_extra"""
        refused = digimon_out_of_format([_card("BT1-010", section="extra")], self.FOUND)

        self.assertEqual([c.reason for c in refused], ["not_digi_egg_in_extra"])

    def test_five_copies_of_a_number_are_refused_with_the_limit(self):
        """over_copy_limit, allowed 4"""
        refused = digimon_out_of_format([_card("BT1-010", qty=5)], self.FOUND)

        self.assertEqual([(c.reason, c.allowed) for c in refused], [("over_copy_limit", 4)])

    def test_a_card_in_the_wrong_section_is_listed_once_with_the_section_reason(self):
        """3 in the Main and 2 in the EXTRA of one Digi-Egg is 5 copies and one wrong
        section: one refusal, the section one, which comes first"""
        deck = [_card("BT1-001", qty=3), _card("BT1-001", qty=2, section="extra")]

        refused = digimon_out_of_format(deck, self.FOUND)

        self.assertEqual([c.reason for c in refused], ["digi_egg_in_main"])

    def test_the_copies_of_a_number_add_over_both_rows(self):
        """Two rows of one number, 3 and 2: 5 copies"""
        deck = [_card("BT1-010", qty=3), _card("BT1-010", qty=2)]

        self.assertEqual(
            [c.reason for c in digimon_out_of_format(deck, self.FOUND)], ["over_copy_limit"]
        )

    def test_an_unknown_card_is_refused(self):
        """digimoncard.io had no card of that number"""
        self.assertEqual(
            digimon_out_of_format([_card("BT9-999")], self.FOUND)[0].reason, "unknown_card"
        )
