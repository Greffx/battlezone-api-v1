"""
@module e2e.test_card_no_picture_e2e

End-to-end of BP-61, Emenda 2, against the real database.

A. The Pokémon catalog keeps the cards TCGdex has no picture of, with an empty
   address in both languages: the local search finds them, the import and the
   saved decklist carry them, and the decklist sent to a tournament does too.
B. The local search answers more than the API did, in three cases that are
   documented in the README and fixed here so nobody "fixes" them back: Portuguese
   past 60 cards, a Portuguese row that matches by the English name only, and a
   term without accent.

TCGdex is the fake of `test_card_catalog_e2e` behind the session of the real client,
except in the one test that sends a list to a tournament, where the format check
asks the real TCGdex, as the tests of BP-58 do. Everything written starts with
`bp61` and is deleted by that literal prefix, listed before it goes; the rows that
test borrows from the card cache are put aside and given back.
"""

import unittest
from unittest.mock import patch

from tests.e2e import test_card_catalog_e2e as catalog
from tests.e2e.e2e_support import E2ETestCase, database_available, table_exists

FORBIDDEN = (
    patch(f"{catalog.TCGDEX}.post", side_effect=AssertionError("TCGdex was called")),
    patch(f"{catalog.TCGDEX}.get", side_effect=AssertionError("TCGdex was called")),
)
HAS_CATALOG = catalog.HAS_CATALOG


def _card(card_id: str, name: str, image: bool = True, set_id: str = "bp61-set") -> dict:
    """An English card of the fake TCGdex."""
    return {
        "id": card_id,
        "name": name,
        "image": f"https://assets.tcgdex.net/en/bp61/{card_id}" if image else None,
        "category": "Pokemon",
        "set": {"id": set_id, "name": "bp61 Edition"},
    }


def _brief(card_id: str, name: str, image: bool = True) -> dict:
    """A Portuguese card of the list of the fake TCGdex."""
    brief = {"id": card_id, "localId": card_id.rsplit("-", 1)[-1], "name": name}

    if image:
        brief["image"] = f"https://assets.tcgdex.net/pt/bp61/{card_id}"

    return brief


GREY = "Pikachu with Grey Felt Hat bp61"
GREY_PT = "Pikachu com Chapéu de Feltro Cinza bp61"


@unittest.skipUnless(HAS_CATALOG, "needs a live database with changeSet 050 applied")
class TestCardsWithNoPictureE2E(catalog._CatalogCase):  # pylint: disable=protected-access
    """A. The catalog keeps the card with no picture, and what carries it"""

    def setUp(self):
        super().setUp()
        self.fake = catalog.FakeTcgdex(
            english=[
                _card("bp61-svp-085", GREY, image=False, set_id="bp61-svp"),
                _card("bp61-pk-1", "bp61 Pocket Blank", image=False, set_id="bp61-pocket"),
            ],
            portuguese=[_brief("bp61-svp-085", GREY_PT, image=False)],
        )
        self._sync(self.fake)

    def _local(self, *request, **kwargs):
        """The request, with every call to TCGdex forbidden."""
        with FORBIDDEN[0], FORBIDDEN[1]:
            return self.client.request(*request, **kwargs)

    def test_the_local_search_finds_the_card_with_no_picture(self):
        """"grey felt hat bp61" finds Pikachu with Grey Felt Hat bp61, by the English name,
        with an empty imageUrl; the Pocket card with no picture is not in the catalog at
        all. (The suffix keeps the real svp-085, which the catalog holds once the job ran,
        out of the answer.)"""
        response = self._local(
            "GET", "/cards/search", params={"game": "pokemon", "q": "grey felt hat bp61"},
            headers=self.player,
        )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            [(card["apiId"], card["name"], card["imageUrl"]) for card in response.json()],
            [("bp61-svp-085", GREY_PT, "")],
        )
        self.assertEqual(
            catalog._count(  # pylint: disable=protected-access
                "SELECT count(*) AS total FROM card WHERE api_id = 'bp61-pk-1'"
            ),
            0,
        )
        self.assertEqual(
            catalog._count(  # pylint: disable=protected-access
                "SELECT count(*) AS total FROM card WHERE api_id = 'bp61-svp-085' "
                "AND image_url = ''"
            ),
            2,
        )

    def test_a_list_with_a_card_with_no_picture_is_imported(self):
        """Found by its name in either language, the copies of the line, an empty imageUrl"""
        for name in (GREY_PT, GREY):
            with self.subTest(name=name):
                response = self._local(
                    "POST", "/cards/import",
                    json={"game": "pokemon", "text": f"3 {name}"}, headers=self.player,
                )

                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["notFound"], [])
                [card] = response.json()["cards"]
                self.assertEqual(
                    (card["apiId"], card["qty"], card["imageUrl"]), ("bp61-svp-085", 3, "")
                )

    def test_the_imported_card_is_saved_in_a_decklist_and_read_back_with_no_picture(self):
        """Minhas decklists takes the empty address, and the download of pictures after
        the response has nothing to fetch and says nothing wrong"""
        imported = self._local(
            "POST", "/cards/import", json={"game": "pokemon", "text": f"2 {GREY}"},
            headers=self.player,
        ).json()["cards"]
        self.addCleanup(
            catalog._run,  # pylint: disable=protected-access
            "DELETE FROM saved_decklist WHERE left(name, 5) = 'bp61 '",
        )

        created = self.client.post(
            "/players/me/decklists", json={"name": "bp61 sem imagem", "game": "pokemon"},
            headers=self.player,
        )
        self.assertEqual(created.status_code, 201, created.text)
        path = "/players/me/decklists/" + str(created.json()["id"])

        with self.assertNoLogs("application.services.card_images_service", "WARNING"):
            saved = self.client.put(
                path,
                json={"cards": imported, "savedAt": 2000},
                headers=self.player,
            )

        self.assertEqual(saved.status_code, 200, saved.text)
        read = self.client.get(path, headers=self.player)
        self.assertEqual(
            [(card["apiId"], card["qty"], card["imageUrl"]) for card in read.json()["cards"]],
            [("bp61-svp-085", 2, "")],
        )


@unittest.skipUnless(HAS_CATALOG, "needs a live database with changeSet 050 applied")
class TestLocalSearchBeyondTheApiE2E(catalog._CatalogCase):  # pylint: disable=protected-access
    """B. Where the local search answers more than the API did, on purpose"""

    def _both(self, term: str, english: list, portuguese: list) -> tuple:
        """The answer of the search by the API, and then by the catalog, of the same cards.

        Returns:
            tuple: the cards of the API and the cards of the catalog, as the route answers
        """
        api = catalog.FakeTcgdex(english=english, portuguese=portuguese)
        post, get = api.installed()

        with post, get:
            from_api = self._search("pokemon", term)

        self.assertEqual(from_api.status_code, 200, from_api.text)
        self.assertTrue(api.requests)
        catalog._run(  # pylint: disable=protected-access
            "DELETE FROM card_search WHERE left(term, 5) = 'bp61 '"
        )
        self._sync(catalog.FakeTcgdex(english=english, portuguese=portuguese))

        with FORBIDDEN[0], FORBIDDEN[1]:
            from_catalog = self._search("pokemon", term)

        self.assertEqual(from_catalog.status_code, 200, from_catalog.text)

        return from_api.json(), from_catalog.json()

    def test_portuguese_past_60_the_api_cut_and_the_catalog_ranks_them_all(self):
        """70 Portuguese cards: the API reads the first 60 of the list, so the best of the
        ranking (the last by id) comes in English; the catalog has all 70 in Portuguese"""
        english = [_card(f"bp61-p-{i:02}", f"bp61 Pika {69 - i:02}") for i in range(70)]
        portuguese = [_brief(f"bp61-p-{i:02}", f"bp61 Pika PT {69 - i:02}") for i in range(70)]

        from_api, from_catalog = self._both("bp61 pika", english, portuguese)

        self.assertEqual((len(from_api), len(from_catalog)), (60, 60))
        self.assertEqual(from_api[0]["name"], "bp61 Pika 00")
        self.assertEqual(from_catalog[0]["name"], "bp61 Pika PT 00")
        self.assertEqual(from_api[0]["apiId"], from_catalog[0]["apiId"])
        self.assertTrue(all("PT" in card["name"] for card in from_catalog))
        # The ten best are the ones the API read no Portuguese name of.
        self.assertEqual(sum("PT" in card["name"] for card in from_api), 50)
        self.assertFalse(any("PT" in card["name"] for card in from_api[:10]))

    def test_a_portuguese_row_that_matches_by_the_english_name_only(self):
        """"dark" finds Sino Sombrio: the API searches the Portuguese names for the
        Portuguese list and so answers the English row; the catalog answers the
        Portuguese row, which holds the English name beside it"""
        english = [_card("bp61-d-1", "bp61 Dark Bell")]
        portuguese = [_brief("bp61-d-1", "bp61 Sino Sombrio")]

        from_api, from_catalog = self._both("bp61 dark", english, portuguese)

        self.assertEqual([card["name"] for card in from_api], ["bp61 Dark Bell"])
        self.assertEqual([card["name"] for card in from_catalog], ["bp61 Sino Sombrio"])

    def test_a_term_without_accent_finds_the_card_with_accent(self):
        """"flabebe" and "pokemon": TCGdex takes the accent as part of the name and the API
        answers nothing; the catalog is searched with no regard to accents"""
        english = [_card("bp61-f-1", "bp61 Flabébé"), _card("bp61-f-2", "bp61 Pokémon Center")]
        portuguese = [
            _brief("bp61-f-1", "bp61 Flabébé"), _brief("bp61-f-2", "bp61 Pokémon Center")
        ]

        for term, expected in (
            ("bp61 flabebe", "bp61 Flabébé"),
            ("bp61 pokemon", "bp61 Pokémon Center"),
        ):
            with self.subTest(term=term):
                from_api, from_catalog = self._both(term, english, portuguese)

                self.assertEqual(from_api, [])
                self.assertEqual([card["name"] for card in from_catalog], [expected])

                catalog._run(  # pylint: disable=protected-access
                    "DELETE FROM card_catalog WHERE game = 'pokemon'"
                )


def _has_decklist() -> bool:
    """Whether the registration decklist table is there."""
    return database_available() and table_exists("decklist") and HAS_CATALOG


@unittest.skipUnless(_has_decklist(), "needs a live database with changeSet 036 applied")
class TestSendingACardWithNoPictureE2E(E2ETestCase):
    """The decklist sent to a Pokémon tournament carries a card with no picture.

    The card is the real svp-085, which TCGdex has no picture of; its row and the
    searches for its name are put in the card cache by the test, so the import is
    answered by the database, and the format check asks the real TCGdex.
    """

    CARD_ID = "svp-085"
    NAME = "Pikachu with Grey Felt Hat"
    TERM = "pikachu with grey felt hat"

    def setUp(self):
        super().setUp()
        self._borrow_the_cache()

    def _borrow_the_cache(self) -> None:
        """Put aside what the cache holds of the card and of the term, and give it back."""
        columns = "game, api_id, name, image_url, type, set_name, lang, name_en, fetched_at"
        cards = catalog._run(  # pylint: disable=protected-access
            f"SELECT {columns}, released_on FROM card "
            "WHERE game = 'pokemon' AND api_id = %(id)s",
            {"id": self.CARD_ID}, fetch=True,
        )
        searches = catalog._run(  # pylint: disable=protected-access
            "SELECT game, term, lang, searched_at, complete FROM card_search "
            "WHERE game = 'pokemon' AND term = %(term)s", {"term": self.TERM}, fetch=True,
        )
        catalog_rows = catalog._run(  # pylint: disable=protected-access
            "SELECT * FROM card_catalog WHERE game = 'pokemon'", fetch=True
        )
        print("bp61 borrowed:", len(cards), "cards,", len(searches), "searches,",
              len(catalog_rows), "catalog rows")
        self._clear()
        self.addCleanup(self._give_back, cards, searches, catalog_rows)

        moment = catalog.datetime_utils.now()
        catalog._run(  # pylint: disable=protected-access
            f"INSERT INTO card ({columns}) VALUES ('pokemon', %(id)s, %(name)s, '', 'Pokemon', "
            "'SVP Black Star Promos', 'en', NULL, %(at)s)",
            {"id": self.CARD_ID, "name": self.NAME, "at": moment},
        )

        for lang in ("pt", "en"):
            catalog._run(  # pylint: disable=protected-access
                "INSERT INTO card_search (game, term, lang, searched_at, complete) "
                "VALUES ('pokemon', %(term)s, %(lang)s, %(at)s, true)",
                {"term": self.TERM, "lang": lang, "at": moment},
            )

    def _clear(self) -> None:
        """Take the card, its searches and the catalog of Pokémon out of the cache."""
        for sql in (
            "DELETE FROM card WHERE game = 'pokemon' AND api_id = %(id)s",
            "DELETE FROM card_search WHERE game = 'pokemon' AND term = %(term)s",
        ):
            catalog._run(sql, {"id": self.CARD_ID, "term": self.TERM})  # pylint: disable=protected-access

        catalog._run("DELETE FROM card_catalog WHERE game = 'pokemon'")  # pylint: disable=protected-access

    def _give_back(self, cards: list, searches: list, catalog_rows: list) -> None:
        """Delete what the test put and restore what it borrowed."""
        self._clear()
        columns = "game, api_id, name, image_url, type, set_name, lang, name_en, fetched_at"

        for row in cards:
            catalog._run(  # pylint: disable=protected-access
                f"INSERT INTO card ({columns}, released_on) VALUES (%(game)s, %(api_id)s, "
                "%(name)s, %(image_url)s, %(type)s, %(set_name)s, %(lang)s, %(name_en)s, "
                "%(fetched_at)s, %(released_on)s)",
                row,
            )

        for row in searches:
            catalog._run(  # pylint: disable=protected-access
                "INSERT INTO card_search (game, term, lang, searched_at, complete) "
                "VALUES (%(game)s, %(term)s, %(lang)s, %(searched_at)s, %(complete)s)",
                row,
            )

        for row in catalog_rows:
            catalog._run(  # pylint: disable=protected-access
                "INSERT INTO card_catalog (game, lang, synced_at, cards) "
                "VALUES (%(game)s, %(lang)s, %(synced_at)s, %(cards)s)",
                row,
            )

    def test_a_list_with_a_card_with_no_picture_is_imported_sent_and_read_back(self):
        """Import by the name, send to a Pokémon tournament of the Expanded format with
        4 of it and 56 Dreepy: 200, the registration confirms, and the card is read
        back with an empty imageUrl"""
        self.tournament_id = self.open_tournament(
            name="bp61 sem imagem", game="pokemon", cardFormat="pokemon_expanded",
            requiresDecklist=True,
        )
        self.seat_player()
        imported = self.client.post(
            "/cards/import", json={"game": "pokemon", "text": f"4 {self.NAME}"},
            headers=self.player,
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["notFound"], [])
        dreepy = {
            "apiId": "sv06-128", "name": "Dreepy", "imageUrl": "", "section": "main", "qty": 56,
        }

        sent = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/decklist/submit",
            json={"cards": [*imported.json()["cards"], dreepy]}, headers=self.player,
        )

        self.assertEqual(sent.status_code, 200, sent.text)
        status = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        ).json()["status"]
        self.assertEqual(status, "confirmed")
        read = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me/decklist", headers=self.player
        )
        grey = [card for card in read.json()["cards"] if card["apiId"] == self.CARD_ID]
        self.assertEqual([(card["qty"], card["imageUrl"]) for card in grey], [(4, "")])



@unittest.skipUnless(_has_decklist(), "needs a live database with changeSet 036 applied")
class TestAnAmbiguousNameTakesThePrintingThatPlaysE2E(E2ETestCase):
    """"1 Pikachu" is the print with a picture and the newest regulation mark, not the first
    promo with none (BP-61, Emenda 3): the card the player meant is one that is sent in the
    Standard without a refusal.

    Real TCGdex and the real catalog, as the other tests that send a list; a database
    without the catalog asks TCGdex, which leaves the cards with no picture out.
    """

    NAMES = ("Pikachu", "Eevee", "Charmander", "Magikarp")
    # No print of Magikarp plays in the Standard of 29/10/2026 (its newest mark is G, which
    # has rotated, and TCGdex knows no legal reprint of the name): the other three do.
    PLAYED = ("Pikachu", "Eevee", "Charmander")

    def test_the_four_names_come_with_the_newest_mark_and_the_ones_that_play_are_sent(self):
        """Import by the names: each is the print with a picture and the newest mark the
        catalog has for the name; the three that have a legal print are sent to a
        Standard tournament with 48 Dreepy: 200 and the registration confirms"""
        self.tournament_id = self.open_tournament(
            name="bp61 nome ambiguo", game="pokemon", cardFormat="pokemon_standard",
            requiresDecklist=True,
        )
        self.seat_player()
        imported = self.client.post(
            "/cards/import",
            json={"game": "pokemon", "text": "\n".join(f"4 {name}" for name in self.NAMES)},
            headers=self.player,
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        self.assertEqual(imported.json()["notFound"], [])
        cards = imported.json()["cards"]
        self.assertEqual(len(cards), 4)
        self.assertTrue(all(card["imageUrl"] for card in cards), cards)
        # Never the base set of 1999 nor the promos of 2014 and 2016.
        self.assertFalse(
            any(card["apiId"].startswith(("base", "2014xy", "2016xy")) for card in cards)
        )
        chosen = {}

        for card in cards:
            [row] = catalog._run(  # pylint: disable=protected-access
                "SELECT name, regulation_mark, (SELECT max(upper(regulation_mark)) FROM card "
                "WHERE game = 'pokemon' AND lang = 'en' AND name = c.name AND image_url <> '') "
                "AS newest FROM card c WHERE game = 'pokemon' AND lang = 'en' "
                "AND api_id = %(id)s",
                {"id": card["apiId"]}, fetch=True,
            )
            chosen[row["name"]] = (card["apiId"], row["regulation_mark"])
            self.assertEqual(row["regulation_mark"].upper(), row["newest"], row)

        print("bp61 chosen:", chosen)
        played = [card for card in cards if card["name"] in self.PLAYED]
        self.assertEqual(len(played), 3)
        dreepy = {
            "apiId": "sv06-128", "name": "Dreepy", "imageUrl": "", "section": "main", "qty": 48,
        }

        sent = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/decklist/submit",
            json={"cards": [*played, dreepy]}, headers=self.player,
        )

        self.assertEqual(sent.status_code, 200, sent.text)

    def test_squirtle_takes_the_newest_mark_with_no_picture_and_is_sent_to_the_standard(self):
        """The newest mark comes before the picture: "1 Squirtle" is mep-039 (J, a promo with
        no picture, shown by its name), and the list goes to a Standard tournament: 200"""
        self.tournament_id = self.open_tournament(
            name="bp61 squirtle", game="pokemon", cardFormat="pokemon_standard",
            requiresDecklist=True,
        )
        self.seat_player()
        imported = self.client.post(
            "/cards/import", json={"game": "pokemon", "text": "4 Squirtle"}, headers=self.player
        )
        self.assertEqual(imported.status_code, 200, imported.text)
        [card] = imported.json()["cards"]
        self.assertEqual((card["apiId"], card["imageUrl"]), ("mep-039", ""))
        dreepy = {
            "apiId": "sv06-128", "name": "Dreepy", "imageUrl": "", "section": "main", "qty": 56,
        }

        sent = self.client.post(
            f"/tournaments/{self.tournament_id}/registrations/me/decklist/submit",
            json={"cards": [card, dreepy]}, headers=self.player,
        )

        self.assertEqual(sent.status_code, 200, sent.text)


@unittest.skipUnless(_has_decklist(), "needs a live database with changeSet 036 applied")
class TestAPictureThatArrivesLaterE2E(E2ETestCase):
    """A list saved with a card that had no picture shows the picture the catalog has now,
    in the draft, the sent list and the saved decklist, and the stored list stays as it was
    (BP-61, Emenda 5).

    Lorcana, whose lists are not checked against an API, and a card of the test."""

    API_ID = "bp61-b2-1"
    LATER = "https://cards.lorcast.io/card/digital/small/bp61-b2-1.avif"
    CARD = {
        "apiId": API_ID, "name": "bp61 Later", "imageUrl": "", "section": "main", "qty": 60,
    }

    def setUp(self):
        super().setUp()
        self.addCleanup(self._clean)
        self._clean()
        catalog._run(  # pylint: disable=protected-access
            "INSERT INTO card (game, api_id, name, image_url, type, set_name, lang, fetched_at) "
            "VALUES ('lorcana', %(id)s, 'bp61 Later', '', 'Character', 'bp61', 'en', %(at)s)",
            {"id": self.API_ID, "at": catalog.datetime_utils.now()},
        )

    def _clean(self) -> None:
        """Delete what the test wrote, by the literal prefix."""
        catalog._run(  # pylint: disable=protected-access
            "DELETE FROM card WHERE game = 'lorcana' AND left(api_id, 5) = 'bp61-'"
        )
        catalog._run(  # pylint: disable=protected-access
            "DELETE FROM saved_decklist WHERE left(name, 5) = 'bp61 '"
        )

    def _images(self, response) -> list:
        """The addresses of the cards of an answer."""
        self.assertEqual(response.status_code, 200, response.text)

        return [card["imageUrl"] for card in response.json()["cards"]]

    def test_the_three_readings_bring_the_picture_and_the_database_keeps_the_empty_address(self):
        """Draft, sent and saved, read before and after the card gets its picture"""
        self.tournament_id = self.open_tournament(
            name="bp61 imagem depois", game="lorcana", requiresDecklist=True
        )
        self.seat_player()
        mine = f"/tournaments/{self.tournament_id}/registrations/me"
        draft = self.client.put(
            f"{mine}/decklist", json={"cards": [self.CARD]}, headers=self.player
        )
        self.assertEqual(self._images(draft), [""])
        registration = self.client.get(mine, headers=self.player).json()["id"]
        sent = self.client.post(f"{mine}/decklist/submit", headers=self.player)
        self.assertEqual(self._images(sent), [""])
        created = self.client.post(
            "/players/me/decklists", json={"name": "bp61 depois", "game": "lorcana"},
            headers=self.player,
        )
        saved_id = created.json()["id"]
        saved = self.client.put(
            f"/players/me/decklists/{saved_id}",
            json={"cards": [self.CARD], "savedAt": 2000}, headers=self.player,
        )
        self.assertEqual(self._images(saved), [""])
        reading = {
            "draft or sent": lambda: self.client.get(f"{mine}/decklist", headers=self.player),
            "organizer": lambda: self.client.get(
                f"/organizers/me/tournaments/{self.tournament_id}/registrations/{registration}"
                "/decklist", headers=self.organizer,
            ),
            "saved": lambda: self.client.get(
                f"/players/me/decklists/{saved_id}", headers=self.player
            ),
        }

        for name, read in reading.items():
            self.assertEqual(self._images(read()), [""], name)

        catalog._run(  # pylint: disable=protected-access
            "UPDATE card SET image_url = %(url)s WHERE game = 'lorcana' AND api_id = %(id)s",
            {"url": self.LATER, "id": self.API_ID},
        )

        for name, read in reading.items():
            self.assertEqual(self._images(read()), [self.LATER], name)

        stored = catalog._run(  # pylint: disable=protected-access
            "SELECT cards FROM decklist WHERE registration_id = %(id)s", {"id": registration},
            fetch=True,
        )
        kept = catalog._run(  # pylint: disable=protected-access
            "SELECT cards FROM saved_decklist WHERE id = %(id)s", {"id": saved_id}, fetch=True,
        )
        self.assertEqual([card["imageUrl"] for card in stored[0]["cards"]], [""])
        self.assertEqual([card["imageUrl"] for card in kept[0]["cards"]], [""])
