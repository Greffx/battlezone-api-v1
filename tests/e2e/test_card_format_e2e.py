"""
@module e2e.test_card_format_e2e

End-to-end of the card format of a tournament (BP-58): choosing it, reading it
back on every side, the lock once the tournament leaves the draft, and the
decklist sent being checked against it with the cards the real APIs know
(TCGdex, Scryfall, YGOPRODeck). Real app, real database, real card APIs.

Tournaments are named with the literal prefix `bp58-` and deleted by id.
Skips when there is no Postgres or the database has not got changeSet 046.
"""

import gc
import threading
import time
import unittest

from fastapi.testclient import TestClient

from application.domain.enums.card_game import CardGame
from application.services.card_images_service import CardImagesService
from main import app
from utils.sql_db_utils import DbUtils

from tests.e2e.e2e_support import (
    E2ETestCase,
    database_available,
    purge_tournament,
    table_exists,
    tournament_payload,
)

NAME = "bp58-formato de cartas"
IMAGE = "https://images.ygoprodeck.com/images/cards_small/89631139.jpg"


def _has_card_format() -> bool:
    """Whether the tournament table has the card_format column (changeSet 046)."""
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


@unittest.skipUnless(_has_card_format(), "needs a live database with changeSet 046 applied")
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

    def test_a_published_tournament_with_no_list_sent_changes_its_format(self):
        """B3: published, nobody sent a list: 200, and the organizer reads it unlocked"""
        self._create(publish=True, game="magic", cardFormat="magic_standard")

        before = self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        )
        changed = self._put(cardFormat="magic_modern")

        self.assertIs(before.json()["cardFormatLocked"], False)
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(changed.json()["cardFormat"], "magic_modern")
        self.assertIs(changed.json()["cardFormatLocked"], False)
        self.assertEqual(changed.json()["storedStatus"], "open")

    def test_a_draft_is_never_locked(self):
        """cardFormatLocked is false in a draft"""
        self._create(game="magic", cardFormat="magic_standard")

        read = self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        )

        self.assertIs(read.json()["cardFormatLocked"], False)

    def test_a_published_tournament_refuses_a_new_game_even_with_no_list_sent(self):
        """409 registration_terms_locked naming the game only: the format asked with
        it is free; the same value is not a change"""
        self._create(publish=True, game="magic", cardFormat="magic_standard")

        game_change = self._put(game="pokemon", cardFormat="pokemon_standard")
        both = self._put(game="pokemon")

        for refused, fields in (
            (game_change, ["game"]),
            (both, ["game"]),
        ):
            with self.subTest(fields=fields):
                self.assertEqual(refused.status_code, 409, refused.text)
                self.assertEqual(
                    refused.json()["resultData"]["reason"], "registration_terms_locked"
                )
                self.assertEqual(refused.json()["resultData"]["details"], {"fields": fields})

        same = self._put(
            game="magic", cardFormat="magic_standard", description="bp58 igual"
        )
        self.assertEqual(same.status_code, 200, same.text)
        self.assertEqual(same.json()["cardFormat"], "magic_standard")


@unittest.skipUnless(_has_card_format(), "needs a live database with changeSet 046 applied")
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

    def _organizer_put(self, **body):
        """Edit the tournament of the test as its organizer."""
        return self.client.put(
            f"/organizers/me/tournaments/{self.tournament_id}", json=body, headers=self.organizer
        )

    def _organizer_read(self) -> dict:
        """The tournament of the test as its organizer reads it."""
        return self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        ).json()

    def _without_cache_row(self, game: str, api_id: str) -> None:
        """Take a card out of the card cache and its picture off the disk for this
        test, and put them back after.

        Args:
            game (str): game of the card
            api_id (str): id of the card on its API
        """
        columns = "game, api_id, name, image_url, type, set_name, lang, name_en, fetched_at"
        connection = DbUtils.connect()

        try:
            with connection.cursor() as cur:
                params = {"game": game, "api_id": api_id}
                cur.execute(
                    f"SELECT {columns} FROM card WHERE game = %(game)s AND api_id = %(api_id)s",
                    params,
                )
                saved = cur.fetchall()
                cur.execute(
                    "DELETE FROM card WHERE game = %(game)s AND api_id = %(api_id)s", params
                )
            connection.commit()
        finally:
            connection.close()

        self.addCleanup(self._put_back_in_cache, game, api_id, saved, columns)

        # The downloaded picture too: where a file is stored the answer carries our
        # own address for it, whatever the cache says.
        picture = CardImagesService().stored(CardGame(game), api_id)

        if picture:
            content = picture.read_bytes()
            picture.unlink()
            self.addCleanup(picture.write_bytes, content)

    @staticmethod
    def _put_back_in_cache(game: str, api_id: str, rows: list, columns: str) -> None:
        """Give the cache its rows back: what the test stored goes, what it took out returns."""
        connection = DbUtils.connect()

        try:
            with connection.cursor() as cur:
                cur.execute(
                    "DELETE FROM card WHERE game = %(game)s AND api_id = %(api_id)s",
                    {"game": game, "api_id": api_id},
                )

                placeholders = ", ".join(f"%({name})s" for name in columns.split(", "))

                for row in rows:
                    cur.execute(f"INSERT INTO card ({columns}) VALUES ({placeholders})", row)
            connection.commit()
        finally:
            connection.close()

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

    def test_after_the_first_list_is_sent_the_format_is_locked_and_the_game_still_is(self):
        """B3: free format before the send (200), the send passes, then 409 naming
        cardFormat, cardFormatLocked true; the game was never free"""
        url = self._owing("magic", "magic_standard")
        self.assertIs(self._organizer_read()["cardFormatLocked"], False)
        free = self._organizer_put(cardFormat="magic_pioneer")
        self.assertEqual(free.status_code, 200, free.text)

        sent = self._submit(url, [{**FOREST, "qty": 60}])
        self.assertEqual(sent.status_code, 200, sent.text)

        locked = self._organizer_put(cardFormat="magic_modern")
        game = self._organizer_put(game="pokemon", cardFormat="pokemon_standard")
        same = self._organizer_put(cardFormat="magic_pioneer", description="bp58 mesmo formato")

        self.assertEqual(locked.status_code, 409, locked.text)
        self.assertEqual(locked.json()["resultData"]["reason"], "registration_terms_locked")
        self.assertEqual(locked.json()["resultData"]["details"], {"fields": ["cardFormat"]})
        self.assertEqual(game.status_code, 409, game.text)
        self.assertEqual(game.json()["resultData"]["details"], {"fields": ["cardFormat", "game"]})
        self.assertEqual(same.status_code, 200, same.text)
        read = self._organizer_read()
        self.assertEqual((read["cardFormat"], read["cardFormatLocked"]), ("magic_pioneer", True))

    def test_a_cancelled_registration_with_a_list_sent_does_not_lock_the_format(self):
        """C3: the only list sent belongs to a registration that gave up: the
        organizer reads the format unlocked and changes it (200); with the
        registration alive, the same send locks it (409)"""
        url = self._owing("magic", "magic_standard")
        sent = self._submit(url, [{**FOREST, "qty": 60}])
        self.assertEqual(sent.status_code, 200, sent.text)

        alive = self._organizer_put(cardFormat="magic_modern")
        self.assertEqual(alive.status_code, 409, alive.text)
        self.assertIs(self._organizer_read()["cardFormatLocked"], True)

        gone = self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        )
        self.assertEqual(gone.status_code, 204, gone.text)
        self.assertEqual(self._status(), "cancelled")

        self.assertIs(self._organizer_read()["cardFormatLocked"], False)
        changed = self._organizer_put(cardFormat="magic_modern")
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(changed.json()["cardFormat"], "magic_modern")

    def _organizer_decklist(self, registration_id: int):
        """The organizer's read of the list of one registration."""
        return self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}"
            f"/registrations/{registration_id}/decklist",
            headers=self.organizer,
        )

    def _sent_at_in_the_listing(self, registration_id: int):
        """decklistSubmittedAt of one row of the organizer listing."""
        rows = self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}/registrations",
            headers=self.organizer,
        ).json()

        return next(row for row in rows if row["id"] == registration_id)["decklistSubmittedAt"]

    def _saved_decklist_of_forests(self) -> list[dict]:
        """Make a saved decklist of the player for Magic, with sixty Forests, and
        answer its cards as the screen reads them. It is deleted afterwards."""
        created = self.client.post(
            "/players/me/decklists",
            json={"name": "bp58-lista salva", "game": "magic"},
            headers=self.player,
        )
        self.assertEqual(created.status_code, 201, created.text)
        saved_id = created.json()["id"]
        self.addCleanup(
            self.client.delete, f"/players/me/decklists/{saved_id}", headers=self.player
        )
        filled = self.client.put(
            f"/players/me/decklists/{saved_id}",
            json={"cards": [{**FOREST, "qty": 60}]},
            headers=self.player,
        )
        self.assertEqual(filled.status_code, 200, filled.text)

        return self.client.get(f"/players/me/decklists/{saved_id}", headers=self.player).json()[
            "cards"
        ]

    def test_the_organizer_reads_no_list_of_a_cancelled_registration(self):
        """E1: confirmed, the sent list and its date are the organizer's; once the player
        gives the seat up, the read is a 404 decklist_not_sent and the listing has no date"""
        url = self._owing("magic", "magic_standard")
        sent = self._submit(url, [{**FOREST, "qty": 60}])
        self.assertEqual(sent.status_code, 200, sent.text)
        registration_id = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        ).json()["id"]

        self.assertEqual(self._status(), "confirmed")
        self.assertIsNotNone(self._sent_at_in_the_listing(registration_id))
        self.assertEqual(self._organizer_decklist(registration_id).status_code, 200)

        gone = self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        )
        self.assertEqual(gone.status_code, 204, gone.text)

        self.assertEqual(self._status(), "cancelled")
        self.assertIsNone(self._sent_at_in_the_listing(registration_id))
        hidden = self._organizer_decklist(registration_id)
        self.assertEqual(hidden.status_code, 404, hidden.text)
        self.assertEqual(hidden.json()["resultData"]["reason"], "decklist_not_sent")

    def test_a_revived_registration_starts_its_list_over(self):
        """D1: send, cancel, change the format, come back. The list it had is gone: the
        player reads an empty one like a new registration, the organizer reads nothing,
        the format is free; a saved decklist of the game is sent (200), and a list
        outside the format is a 409"""
        url = self._owing("magic", "magic_standard")
        sent = self._submit(url, [{**FOREST, "qty": 60}])
        self.assertEqual(sent.status_code, 200, sent.text)
        registration_id = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        ).json()["id"]
        self.assertIsNotNone(self._sent_at_in_the_listing(registration_id))

        gone = self.client.delete(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        )
        self.assertEqual(gone.status_code, 204, gone.text)
        changed = self._organizer_put(cardFormat="magic_modern")
        self.assertEqual(changed.status_code, 200, changed.text)

        self.seat_player()

        self.assertEqual(self._status(), "requires_decklist")
        mine = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me/decklist", headers=self.player
        )
        self.assertEqual(mine.status_code, 200, mine.text)
        self.assertEqual(
            mine.json(),
            {
                "registrationId": registration_id,
                "cards": [],
                "submittedAt": None,
                "updatedAt": None,
            },
        )
        hidden = self._organizer_decklist(registration_id)
        self.assertEqual(hidden.status_code, 404, hidden.text)
        self.assertEqual(hidden.json()["resultData"]["reason"], "decklist_not_sent")
        self.assertIsNone(self._sent_at_in_the_listing(registration_id))
        self.assertIs(self._organizer_read()["cardFormatLocked"], False)

        refused = self._submit(url, [{**OKO, "qty": 1}, {**FOREST, "qty": 59}])
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(refused.json()["resultData"]["reason"], "decklist_out_of_format")
        self.assertEqual(self._status(), "requires_decklist")
        self.assertIs(self._organizer_read()["cardFormatLocked"], False)

        valid = self._submit(url, self._saved_decklist_of_forests())
        self.assertEqual(valid.status_code, 200, valid.text)
        self.assertEqual(self._status(), "confirmed")
        self.assertIs(self._organizer_read()["cardFormatLocked"], True)
        shown = self._organizer_decklist(registration_id).json()["cards"]
        self.assertEqual([(c["apiId"], c["qty"]) for c in shown], [(FOREST["apiId"], 60)])

    def test_a_draft_alone_does_not_lock_the_format(self):
        """Only a list SENT locks: a saved draft leaves the format free"""
        self._owing("magic", "magic_standard")
        self.client.put(
            f"/tournaments/{self.tournament_id}/registrations/me/decklist",
            json={"cards": [FOREST]},
            headers=self.player,
        )

        changed = self.client.put(
            f"/organizers/me/tournaments/{self.tournament_id}",
            json={"cardFormat": "magic_legacy"},
            headers=self.organizer,
        )

        self.assertEqual(changed.status_code, 200, changed.text)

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

    def test_a_card_nobody_knows_has_no_picture_in_the_three_unchecked_games(self):
        """C1: Lorcana, One Piece and Riftbound take a made-up id (200), keep the name
        and lose the address of another host, as the organizer reads it"""
        for game, card_format, minimum in (
            ("lorcana", "lorcana_core", 60),
            ("one_piece", "one_piece_standard", 50),
            ("riftbound", "riftbound_standard", 40),
        ):
            with self.subTest(game=game):
                url = self._owing(game, card_format)
                self.addCleanup(purge_tournament, self.tournament_id)
                card = {
                    **_card(f"bp58-{game}-1", "bp58 carta do cliente", minimum),
                    "imageUrl": FORGED_IMAGE,
                }

                sent = self._submit(url, [card])

                self.assertEqual(sent.status_code, 200, sent.text)
                registration_id = self.client.get(
                    f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
                ).json()["id"]
                read = self.client.get(
                    f"/organizers/me/tournaments/{self.tournament_id}"
                    f"/registrations/{registration_id}/decklist",
                    headers=self.organizer,
                )
                self.assertEqual(read.status_code, 200, read.text)
                stored = read.json()["cards"][0]
                self.assertEqual(stored["imageUrl"], "")
                self.assertEqual(stored["name"], "bp58 carta do cliente")

    def test_a_known_card_with_no_cache_row_goes_around_the_whole_cycle(self):
        """C2: the card is on Scryfall and not in the cache: the send answers no
        picture (200), the GET shows it, the screen sends it back as it read it
        (200) and saves it as a draft (200)"""
        mountain = "85177bd7-6c50-48da-b692-ae5fe7bd357c"
        self._without_cache_row("magic", mountain)
        url = self._owing("magic", "magic_standard")
        draft_url = f"/tournaments/{self.tournament_id}/registrations/me/decklist"

        sent = self._submit(url, [_card(mountain, "Mountain", 60)])
        self.assertEqual(sent.status_code, 200, sent.text)
        self.assertEqual(sent.json()["cards"][0]["imageUrl"], "")

        read = self.client.get(draft_url, headers=self.player)
        self.assertEqual(read.json()["cards"][0]["imageUrl"], "")
        again = self.client.post(url, json={"cards": read.json()["cards"]}, headers=self.player)
        self.assertEqual(again.status_code, 200, again.text)

        # The draft of another registration takes the same list, as the screen read it.
        first_tournament = self.tournament_id
        self._owing("magic", "magic_standard")
        self.addCleanup(purge_tournament, first_tournament)
        saved = self.client.put(
            f"/tournaments/{self.tournament_id}/registrations/me/decklist",
            json={"cards": read.json()["cards"]},
            headers=self.player,
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["cards"][0]["imageUrl"], "")

    def test_lorcana_has_no_automatic_check(self):
        """No API says what is legal there: the format only informs and the list is sent"""
        url = self._owing("lorcana", "lorcana_core")

        sent = self._submit(url, [_card("bp58-lorcana-1", "bp58 carta", 60)])

        self.assertEqual(sent.status_code, 200, sent.text)


@unittest.skipUnless(_has_card_format(), "needs a live database with changeSet 046 applied")
class TestFormatChangeRaceE2E(E2ETestCase):
    """B3: the edit and the send meet at the row of the tournament"""

    HOLD_SECONDS = 1.5

    def setUp(self):
        super().setUp()
        self.client = _ReleasingClient(app)
        self.tournament_id = self.open_tournament(
            name=NAME, game="magic", cardFormat="magic_standard", requiresDecklist=True
        )
        self.seat_player()
        self.registration_id = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        ).json()["id"]
        saved = self.client.put(
            f"/tournaments/{self.tournament_id}/registrations/me/decklist",
            json={"cards": [{**FOREST, "qty": 60}]},
            headers=self.player,
        )
        self.assertEqual(saved.status_code, 200, saved.text)

    def _edit_while_the_row_is_held(self, send_meanwhile: bool):
        """Hold the row of the tournament as a send does, start the edit of the
        format in another thread, and let go after a while.

        Args:
            send_meanwhile (bool): whether the send is written under the lock
        Returns:
            tuple: the answer of the edit and how long it waited
        """
        answer = {}

        def edit_format():
            started = time.monotonic()
            answer["response"] = TestClient(app).put(
                f"/organizers/me/tournaments/{self.tournament_id}",
                json={"cardFormat": "magic_modern"},
                headers=self.organizer,
            )
            answer["waited"] = time.monotonic() - started

        holder = DbUtils.connect()
        self.addCleanup(holder.close)

        with holder.cursor() as cur:
            cur.execute(
                "SELECT id FROM tournament WHERE id = %(id)s FOR UPDATE",
                {"id": self.tournament_id},
            )
            worker = threading.Thread(target=edit_format)
            worker.start()
            time.sleep(self.HOLD_SECONDS)
            still_waiting = worker.is_alive()

            if send_meanwhile:
                cur.execute(
                    "UPDATE decklist SET submitted_at = NOW() WHERE registration_id = %(id)s",
                    {"id": self.registration_id},
                )

        holder.commit()
        worker.join(timeout=30)

        return answer, still_waiting

    def test_an_edit_waits_for_the_send_and_then_finds_the_list_sent(self):
        """The edit does not answer while the send holds the row; the send lands first,
        so the edit is refused (409) and the format is the old one"""
        answer, still_waiting = self._edit_while_the_row_is_held(send_meanwhile=True)

        self.assertTrue(still_waiting, "the edit did not wait for the row of the tournament")
        self.assertEqual(answer["response"].status_code, 409, answer["response"].text)
        self.assertGreaterEqual(answer["waited"], self.HOLD_SECONDS)
        read = self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}", headers=self.organizer
        ).json()
        self.assertEqual((read["cardFormat"], read["cardFormatLocked"]), ("magic_standard", True))

    def test_an_edit_that_waited_with_no_send_goes_through(self):
        """Held and let go with nothing sent: the edit waits, then writes"""
        answer, still_waiting = self._edit_while_the_row_is_held(send_meanwhile=False)

        self.assertTrue(still_waiting)
        self.assertEqual(answer["response"].status_code, 200, answer["response"].text)
        self.assertEqual(answer["response"].json()["cardFormat"], "magic_modern")
