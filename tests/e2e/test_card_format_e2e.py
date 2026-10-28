"""
@module e2e.test_card_format_e2e

End-to-end of the card format of a tournament (BP-58): choosing it, reading it
back on every side, the lock once the tournament leaves the draft, and the
decklist sent being checked against it with the cards the real APIs know
(TCGdex, Scryfall, YGOPRODeck). Real app, real database, real card APIs.

Tournaments are named with the literal prefix `bp58-` and deleted by id.
Skips when there is no Postgres or the database has not got changeSet 044.
"""

import gc
import unittest

from fastapi.testclient import TestClient

from main import app
from utils.sql_db_utils import DbUtils

from tests.e2e.e2e_support import (
    E2ETestCase,
    database_available,
    table_exists,
    tournament_payload,
)

NAME = "bp58-formato de cartas"
IMAGE = "https://images.ygoprodeck.com/images/cards_small/89631139.jpg"


def _has_card_format() -> bool:
    """Whether the tournament table has the card_format column (changeSet 044)."""
    if not database_available() or not table_exists("tournament"):
        return False

    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = 'tournament' AND column_name = 'card_format'"
            )

            return cur.fetchone() is not None
    finally:
        connection.close()


FORGED_IMAGE = "https://evil.example/forged.jpg"


def _card(api_id: str, name: str, qty: int, section: str = "main") -> dict:
    """A card of a decklist body."""
    return {"apiId": api_id, "name": name, "imageUrl": IMAGE, "section": section, "qty": qty}


# Cards confirmed on the real APIs on 27/10/2026.
PIKACHU_G = _card("svp-101", "Pikachu", 4)  # SVP Black Star Promos, mark G, not Standard
ULTRA_BALL_G = _card("sv01-196", "Ultra Ball", 4)  # mark G, reprinted legal as me01-131
DREEPY = _card("sv06-128", "Dreepy", 56)  # mark H, Standard
POT_OF_GREED = _card("55144522", "Pot of Greed", 1)  # Forbidden on the TCG banlist
MONSTER_REBORN = "83764719"  # Limited on the TCG banlist
BLUE_EYES = _card("89631139", "Blue-Eyes White Dragon", 39)
OKO = _card("3462a3d0-5552-49fa-9eb7-100960c55891", "Oko, Thief of Crowns", 1)  # Modern: banned
FOREST = _card("2e781bfd-f8cb-4d20-b977-4359f3a21311", "Forest", 59)


# The list of the user (Pokémon TCG Live export): 60 cards, all played in Standard.
USER_LIST = """Pokémon: 19
4 Dreepy TWM 128
4 Drakloak TWM 129
3 Dragapult ex TWM 130
2 Munkidori TWM 95
2 Budew ASC 16
1 Dunsparce TEF 128
1 Dudunsparce TEF 129
1 Meowth ex POR 62
1 Fezandipiti ex ASC 142

Trainer: 32
4 Lillie's Determination MEG 119
3 Boss's Orders MEG 114
2 Crispin SCR 133
1 Rosa's Encouragement POR 84
1 Judge POR 76
4 Buddy-Buddy Poffin TEF 144
4 Poké Pad POR 81
4 Crushing Hammer POR 71
3 Ultra Ball MEG 131
3 Night Stretcher ASC 196
1 Unfair Stamp TWM 165
2 Risky Ruins MEG 127

Energy: 9
3 Fire Energy MEE 10
3 Psychic Energy MEE 13
3 Darkness Energy MEE 15
"""


class _ReleasingClient(TestClient):
    """A test client that lets go of the connections of each request.

    shortcut: see the same class in test_decklist_e2e; every repository of a
    request leaves its connection to the garbage collector.
    """

    def request(self, *args, **kwargs):  # pylint: disable=arguments-differ
        """Send the request, then collect the repositories it left behind."""
        response = super().request(*args, **kwargs)
        gc.collect()

        return response


@unittest.skipUnless(_has_card_format(), "needs a live database with changeSet 044 applied")
class TestCardFormatE2E(E2ETestCase):
    """The card format on the tournament routes"""

    def setUp(self):
        super().setUp()
        self.client = _ReleasingClient(app)

    def _create(self, publish: bool = False, **overrides) -> int:
        """Create a tournament of this suite, published or not, deleted afterwards."""
        overrides = {"name": NAME, **overrides}
        tournament_id = (
            self.open_tournament(**overrides) if publish else self.create_tournament(**overrides)
        )
        self.tournament_id = tournament_id

        return tournament_id

    def _put(self, **body):
        """Edit the tournament of the test as its organizer."""
        return self.client.put(
            f"/organizers/me/tournaments/{self.tournament_id}", json=body, headers=self.organizer
        )

    def test_a_pokemon_tournament_is_created_with_its_format_and_read_back_everywhere(self):
        """POST answers cardFormat; the organizer, the open listing, the detail and
        Minhas inscrições all carry it"""
        created = self.client.post(
            "/organizers/me/tournaments",
            json=self._body(game="pokemon", cardFormat="pokemon_standard"),
            headers=self.organizer,
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.tournament_id = created.json()["id"]
        self.assertEqual(created.json()["cardFormat"], "pokemon_standard")

        self.client.post(
            f"/organizers/me/tournaments/{self.tournament_id}/publish", headers=self.organizer
        )
        self.seat_player()

        organizer = self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        )
        detail = self.client.get(f"/tournaments/{self.tournament_id}")
        listed = self.client.get("/tournaments", params={"game": "pokemon", "pageSize": 100})
        mine = self.client.get("/players/me/registrations", headers=self.player)

        self.assertEqual(organizer.json()["cardFormat"], "pokemon_standard")
        self.assertEqual(detail.json()["cardFormat"], "pokemon_standard")
        self.assertEqual(
            [item["cardFormat"] for item in listed.json() if item["id"] == self.tournament_id],
            ["pokemon_standard"],
        )
        self.assertEqual(
            [
                item["tournament"]["cardFormat"]
                for item in mine.json()["items"]
                if item["tournamentId"] == self.tournament_id
            ],
            ["pokemon_standard"],
        )

    def _body(self, **overrides) -> dict:
        """The body of a create, named with the prefix of this suite."""
        return tournament_payload(self.company_id, name=NAME, **overrides)

    def test_the_format_has_to_belong_to_the_game(self):
        """422 card_format_not_in_game for a Magic format on a Pokémon tournament,
        and 422 at the border for a missing or unknown one; nothing is created"""
        mismatched = self.client.post(
            "/organizers/me/tournaments",
            json=self._body(game="pokemon", cardFormat="magic_modern"),
            headers=self.organizer,
        )
        self.assertEqual(mismatched.status_code, 422, mismatched.text)
        self.assertEqual(mismatched.json()["resultData"]["reason"], "card_format_not_in_game")

        missing = self._body(game="pokemon")
        del missing["cardFormat"]
        unknown = self._body(game="pokemon", cardFormat="pokemon_goat")

        for body in (missing, unknown):
            with self.subTest(body=body.get("cardFormat")):
                refused = self.client.post(
                    "/organizers/me/tournaments", json=body, headers=self.organizer
                )

                self.assertEqual(refused.status_code, 422, refused.text)

    def test_a_draft_changes_its_format_and_a_new_game_takes_the_default(self):
        """Nobody signed up: Standard to Expanded; then the game goes to Magic with
        no format, and the format is the default of Magic"""
        self._create(game="pokemon", cardFormat="pokemon_standard")

        expanded = self._put(cardFormat="pokemon_expanded")
        self.assertEqual(expanded.status_code, 200, expanded.text)
        self.assertEqual(expanded.json()["cardFormat"], "pokemon_expanded")

        magic = self._put(game="magic")
        self.assertEqual(magic.status_code, 200, magic.text)
        self.assertEqual(
            (magic.json()["game"], magic.json()["cardFormat"]), ("magic", "magic_standard")
        )

        wrong = self._put(cardFormat="pokemon_standard")
        self.assertEqual(wrong.status_code, 422, wrong.text)
        self.assertEqual(wrong.json()["resultData"]["reason"], "card_format_not_in_game")

    def test_a_published_tournament_refuses_a_new_format_or_game(self):
        """409 registration_terms_locked naming the field; the same value is not a change"""
        self._create(publish=True, game="magic", cardFormat="magic_standard")

        format_change = self._put(cardFormat="magic_modern")
        game_change = self._put(game="pokemon", cardFormat="pokemon_standard")
        both = self._put(game="pokemon")

        for refused, fields in (
            (format_change, ["cardFormat"]),
            (game_change, ["cardFormat", "game"]),
            (both, ["game"]),
        ):
            with self.subTest(fields=fields):
                self.assertEqual(refused.status_code, 409, refused.text)
                self.assertEqual(
                    refused.json()["resultData"]["reason"], "registration_terms_locked"
                )
                self.assertEqual(refused.json()["resultData"]["details"], {"fields": fields})

        same = self._put(game="magic", cardFormat="magic_standard", description="bp58 igual")
        self.assertEqual(same.status_code, 200, same.text)
        self.assertEqual(same.json()["cardFormat"], "magic_standard")


@unittest.skipUnless(_has_card_format(), "needs a live database with changeSet 044 applied")
class TestDecklistFormatE2E(E2ETestCase):
    """POST /tournaments/{id}/registrations/me/decklist/submit, checked against the format"""

    def setUp(self):
        super().setUp()
        self.client = _ReleasingClient(app)

    def _owing(self, game: str, card_format: str) -> str:
        """Open a tournament that asks for a list, sign the player up and pay.

        Returns:
            str: the submit route of the player in it
        """
        self.tournament_id = self.open_tournament(
            name=NAME, game=game, cardFormat=card_format, requiresDecklist=True
        )
        self.seat_player()

        return f"/tournaments/{self.tournament_id}/registrations/me/decklist/submit"

    def _status(self) -> str:
        """Status of the registration of the player, as they read it."""
        return self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        ).json()["status"]

    def _submit(self, url: str, cards: list[dict]):
        """Send a list as the player."""
        return self.client.post(url, json={"cards": cards}, headers=self.player)

    def test_pokemon_a_pikachu_of_mark_g_is_refused_and_nothing_confirms(self):
        """409 decklist_out_of_format naming only the Pikachu, with its mark G; the
        registration still owes the list"""
        url = self._owing("pokemon", "pokemon_standard")

        refused = self._submit(url, [PIKACHU_G, DREEPY])

        self.assertEqual(refused.status_code, 409, refused.text)
        result = refused.json()["resultData"]
        self.assertEqual(result["reason"], "decklist_out_of_format")
        self.assertEqual(result["details"]["format"], "pokemon_standard")
        self.assertEqual(
            result["details"]["cards"],
            [{"apiId": "svp-101", "name": "Pikachu", "reason": "regulation_mark", "mark": "G"}],
        )
        self.assertEqual(self._status(), "requires_decklist")

    def test_pokemon_an_ultra_ball_of_mark_g_is_accepted_for_its_legal_reprint(self):
        """The mark G printing is out of Standard but the card is played: the list
        is sent and the registration confirms"""
        url = self._owing("pokemon", "pokemon_standard")

        sent = self._submit(url, [ULTRA_BALL_G, DREEPY])

        self.assertEqual(sent.status_code, 200, sent.text)
        self.assertEqual(self._status(), "confirmed")

    def test_pokemon_the_list_of_the_user_passes_in_standard(self):
        """Imported as the screen does and sent as it comes: 60 cards, none refused"""
        url = self._owing("pokemon", "pokemon_standard")
        imported = self.client.post(
            "/cards/import", json={"game": "pokemon", "text": USER_LIST}, headers=self.player
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["notFound"], [])
        self.assertEqual(sum(card["qty"] for card in imported.json()["cards"]), 60)

        sent = self._submit(url, imported.json()["cards"])

        self.assertEqual(sent.status_code, 200, sent.text)
        self.assertEqual(self._status(), "confirmed")

    def test_pokemon_the_same_pikachu_passes_in_expanded(self):
        """legal.expanded is true for the printing"""
        url = self._owing("pokemon", "pokemon_expanded")

        sent = self._submit(url, [PIKACHU_G, DREEPY])

        self.assertEqual(sent.status_code, 200, sent.text)

    def test_pokemon_a_made_up_card_id_is_refused_as_unknown(self):
        """No API record of it: it is no way around the check"""
        url = self._owing("pokemon", "pokemon_standard")

        refused = self._submit(url, [_card("bp58-zzz-1", "bp58 carta inventada", 60)])

        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(
            refused.json()["resultData"]["details"]["cards"][0]["reason"], "unknown_card"
        )

    def test_yugioh_pot_of_greed_and_two_copies_of_a_limited_card_are_refused(self):
        """Forbidden is banned; a Limited card twice is over_copy_limit with allowed 1;
        both are listed, in one answer"""
        url = self._owing("yugioh", "yugioh_advanced")

        refused = self._submit(
            url,
            [
                POT_OF_GREED,
                _card(MONSTER_REBORN, "Monster Reborn", 2),
                _card(BLUE_EYES["apiId"], BLUE_EYES["name"], 37),
            ],
        )

        self.assertEqual(refused.status_code, 409, refused.text)
        details = refused.json()["resultData"]["details"]
        # The names are the server's, in Portuguese where the cache has the card.
        names = {
            "55144522": ("Pot of Greed", "Pote da Ganância"),
            MONSTER_REBORN: ("Monster Reborn", "Reviver Monstro"),
        }
        for card in details["cards"]:
            self.assertIn(card.pop("name"), names[card["apiId"]])
        self.assertEqual(
            details,
            {
                "format": "yugioh_advanced",
                "cards": [
                    {"apiId": "55144522", "reason": "banned"},
                    {"apiId": MONSTER_REBORN, "reason": "over_copy_limit", "allowed": 1},
                ],
            },
        )

    def test_yugioh_one_copy_of_the_limited_card_is_sent(self):
        """The same list with a single Monster Reborn confirms"""
        url = self._owing("yugioh", "yugioh_advanced")

        sent = self._submit(url, [_card(MONSTER_REBORN, "Monster Reborn", 1), BLUE_EYES])

        self.assertEqual(sent.status_code, 200, sent.text)
        self.assertEqual(self._status(), "confirmed")

    def test_magic_a_card_banned_in_modern_is_refused_and_legal_in_standard(self):
        """Oko is banned in Modern; Standard does not have it at all (not_legal)"""
        modern = self._owing("magic", "magic_modern")

        refused = self._submit(modern, [OKO, FOREST])

        self.assertEqual(refused.status_code, 409, refused.text)
        cards = refused.json()["resultData"]["details"]["cards"]
        self.assertIn("Oko", cards[0].pop("name"))
        self.assertEqual(cards, [{"apiId": OKO["apiId"], "reason": "banned"}])

    def test_magic_a_list_of_basic_lands_is_sent(self):
        """Forest is legal everywhere"""
        url = self._owing("magic", "magic_standard")

        sent = self._submit(url, [{**FOREST, "qty": 60}])

        self.assertEqual(sent.status_code, 200, sent.text)

    def test_the_name_and_the_picture_of_a_sent_card_are_the_servers(self):
        """B1: the id of Blue-Eyes sent as Pot of Greed, and the Forest sent as Oko with a
        picture of another host, are stored with their own name and picture; the
        answer and the later read agree"""
        url = self._owing("yugioh", "yugioh_advanced")
        forged = {**BLUE_EYES, "name": "Pot of Greed", "qty": 40, "imageUrl": FORGED_IMAGE}

        sent = self._submit(url, [forged])

        self.assertEqual(sent.status_code, 200, sent.text)
        card = sent.json()["cards"][0]
        self.assertEqual(card["apiId"], BLUE_EYES["apiId"])
        self.assertNotEqual(card["name"], "Pot of Greed")
        self.assertIn(card["name"], ("Blue-Eyes White Dragon", "Dragão Branco de Olhos Azuis"))
        self.assertNotEqual(card["imageUrl"], FORGED_IMAGE)
        read = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me/decklist", headers=self.player
        )
        self.assertEqual(read.json()["cards"][0]["name"], card["name"])
        self.assertNotEqual(read.json()["cards"][0]["imageUrl"], FORGED_IMAGE)

    def test_the_refusal_names_the_card_as_the_server_does(self):
        """B1: Oko sent as Forest is refused as Oko, never as the Forest it was called"""
        url = self._owing("magic", "magic_modern")

        refused = self._submit(url, [{**OKO, "name": "Forest", "qty": 1}, FOREST])

        self.assertEqual(refused.status_code, 409, refused.text)
        names = [card["name"] for card in refused.json()["resultData"]["details"]["cards"]]
        self.assertEqual(len(names), 1)
        self.assertIn("Oko", names[0])

    def test_a_draft_is_saved_whatever_the_cards(self):
        """The PUT does not check the format, like it does not check the minimum"""
        self._owing("pokemon", "pokemon_standard")

        saved = self.client.put(
            f"/tournaments/{self.tournament_id}/registrations/me/decklist",
            json={"cards": [PIKACHU_G]},
            headers=self.player,
        )

        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(self._status(), "requires_decklist")

    def test_lorcana_has_no_automatic_check(self):
        """No API says what is legal there: the format only informs and the list is sent"""
        url = self._owing("lorcana", "lorcana_core")

        sent = self._submit(url, [_card("bp58-lorcana-1", "bp58 carta", 60)])

        self.assertEqual(sent.status_code, 200, sent.text)
