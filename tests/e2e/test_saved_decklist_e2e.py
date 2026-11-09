"""
@module e2e.test_saved_decklist_e2e

End-to-end of "Minhas decklists" (BP-56): the decklists a player keeps per
game, outside any tournament. Real app, real database, no mocks; skips when
there is no Postgres or the database has not got changeSet 042.

Every list this suite writes has a name starting with NAME_PREFIX, and only
those are deleted afterwards: the seeded player is shared with whoever uses the
development database.
"""

import unittest

from tests.e2e.e2e_support import E2ETestCase, auth_header, table_exists
from utils.sql_db_utils import DbUtils

HAS_TABLE = table_exists("saved_decklist")

URL = "/players/me/decklists"
NAME_PREFIX = "E2E BP56 "
STRANGER_EMAIL = "e2e-bp56-stranger-player@example.com"


def _card(api_id: str, section: str = "main", qty: int = 1) -> dict:
    """A card of a list, as the screen sends it."""
    return {
        "apiId": api_id,
        "name": f"Card {api_id}",
        "imageUrl": f"https://images.ygoprodeck.com/images/cards/{api_id}.jpg",
        "section": section,
        "qty": qty,
    }


def _execute(sql: str, params: dict) -> list:
    """Run one statement on its own connection and commit it."""
    connection = DbUtils.connect()

    try:
        with connection.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
            connection.commit()

            return rows
    finally:
        connection.close()


def _create_stranger_player() -> int:
    """Seed a second player account straight through SQL.

    Returns:
        int: id of the player profile that was created
    """
    _delete_stranger_player()
    [user] = _execute(
        """
        INSERT INTO users (name, email, phone, status, password)
        VALUES ('E2E BP56 jogador', %(email)s, '11999990000', TRUE, 'not-a-usable-hash')
        RETURNING id
        """,
        {"email": STRANGER_EMAIL},
    )
    [player] = _execute(
        """
        INSERT INTO player (user_id, name, email)
        VALUES (%(user_id)s, 'E2E BP56 jogador', %(email)s)
        RETURNING id
        """,
        {"user_id": user["id"], "email": STRANGER_EMAIL},
    )

    return player["id"]


def _delete_stranger_player() -> None:
    """Remove the second player, its decklists and the account behind it."""
    _execute(
        """
        DELETE FROM saved_decklist
        WHERE player_id IN (
            SELECT p.id FROM player p JOIN users u ON u.id = p.user_id
            WHERE u.email = %(email)s
        )
        """,
        {"email": STRANGER_EMAIL},
    )
    _execute(
        "DELETE FROM player WHERE user_id IN (SELECT id FROM users WHERE email = %(email)s)",
        {"email": STRANGER_EMAIL},
    )
    _execute("DELETE FROM users WHERE email = %(email)s", {"email": STRANGER_EMAIL})


def _purge_own_lists() -> None:
    """Delete the lists of this suite, by their literal name prefix."""
    _execute(
        "DELETE FROM saved_decklist WHERE left(name, %(size)s) = %(prefix)s",
        {"size": len(NAME_PREFIX), "prefix": NAME_PREFIX},
    )


@unittest.skipUnless(HAS_TABLE, "needs a live database with changeSet 042 applied")
class TestSavedDecklistE2E(E2ETestCase):
    """The six routes of the saved decklists"""

    def setUp(self):
        super().setUp()
        self.addCleanup(_purge_own_lists)
        self.addCleanup(_delete_stranger_player)
        self.stranger_id = _create_stranger_player()
        self.stranger = auth_header(STRANGER_EMAIL)

    def _create(self, name: str, game: str = "yugioh", headers: dict = None) -> dict:
        """Create a list and answer its body."""
        response = self.client.post(
            URL, json={"name": NAME_PREFIX + name, "game": game}, headers=headers or self.player
        )
        self.assertEqual(response.status_code, 201, response.text)

        return response.json()

    def _summary(self, decklist_id: int, headers: dict = None) -> dict:
        """The item of one list in the list of the player."""
        items = self.client.get(URL, headers=headers or self.player).json()

        return next((item for item in items if item["id"] == decklist_id), None)

    def test_create_save_list_rename_duplicate_delete(self):
        """The whole life of a list, with the savedAt rule and the counts"""
        created = self._create("Dragões")
        path = f"{URL}/{created["id"]}"
        self.assertEqual(created["cards"], [])
        self.assertEqual(created["game"], "yugioh")

        summary = self._summary(created["id"])
        self.assertEqual(
            (summary["mainCount"], summary["extraCount"], summary["sideCount"], summary["cover"]),
            (0, 0, 0, []),
        )

        cards = [
            _card("1", qty=3),
            _card("x", "extra", qty=2),
            _card("2"),
            _card("s", "side"),
            _card("3", qty=2),
            _card("4"),
        ]
        saved = self.client.put(
            path,
            json={"cards": cards, "savedAt": 2000, "game": "magic"},
            headers=self.player,
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["game"], "yugioh")

        older = self.client.put(
            path, json={"cards": [], "savedAt": 1999}, headers=self.player
        )
        self.assertEqual(older.status_code, 200, older.text)
        self.assertEqual(len(older.json()["cards"]), 6)

        summary = self._summary(created["id"])
        self.assertEqual(
            (summary["mainCount"], summary["extraCount"], summary["sideCount"]), (7, 2, 1)
        )
        self.assertEqual(len(summary["cover"]), 3)

        renamed = self.client.put(
            path, json={"name": NAME_PREFIX + "Olhos Azuis"}, headers=self.player
        )
        self.assertEqual(renamed.json()["name"], NAME_PREFIX + "Olhos Azuis")
        self.assertEqual(len(renamed.json()["cards"]), 6)

        copy = self.client.post(f"{path}/duplicate", headers=self.player)
        self.assertEqual(copy.status_code, 201, copy.text)
        self.assertEqual(copy.json()["name"], NAME_PREFIX + "Olhos Azuis (cópia)")
        self.assertEqual(len(copy.json()["cards"]), 6)

        self.assertEqual(
            self.client.delete(path, headers=self.player).status_code, 204
        )
        self.assertEqual(
            self.client.get(path, headers=self.player).status_code, 404
        )

    def test_the_oracle_name_is_stored_and_read_back_and_a_list_without_it_is_200(self):
        """BP-74 B1: `oracleName` goes into the JSONB of the list and comes back in the GET; a
        card of an older screen, with no such key, comes back with `null`"""
        created = self._create("Oracle", game="magic")
        path = f"{URL}/{created["id"]}"
        named = {**_card("bp74-oracle-1"), "oracleName": "tavern swindler"}

        saved = self.client.put(path, json={"cards": [named], "savedAt": 2000}, headers=self.player)
        self.assertEqual(saved.status_code, 200, saved.text)
        read = self.client.get(path, headers=self.player)
        self.assertEqual(read.json()["cards"][0]["oracleName"], "tavern swindler")
        [row] = _execute(
            "SELECT cards->0->>'oracleName' AS oracle FROM saved_decklist WHERE id = %(id)s",
            {"id": created["id"]},
        )
        self.assertEqual(row["oracle"], "tavern swindler")

        old = self.client.put(
            path, json={"cards": [_card("bp74-oracle-2")], "savedAt": 3000}, headers=self.player
        )
        self.assertEqual(old.status_code, 200, old.text)
        self.assertIsNone(old.json()["cards"][0]["oracleName"])

    def test_an_oracle_name_of_exactly_200_is_stored_and_one_of_201_is_refused(self):
        """BP-74 Emenda 6, B4: the limit of the request is the one the search stays under"""
        created = self._create("Oracle 200", game="magic")
        path = f"{URL}/{created["id"]}"

        for length, status in ((200, 200), (201, 422)):
            with self.subTest(length=length):
                card = {**_card("bp74-oracle-3"), "oracleName": "a" * length}
                saved = self.client.put(
                    path, json={"cards": [card], "savedAt": 4000 + length}, headers=self.player
                )
                self.assertEqual(saved.status_code, status, saved.text[:200])

        read = self.client.get(path, headers=self.player)
        self.assertEqual(read.json()["cards"][0]["oracleName"], "a" * 200)

    def test_a_rename_keeps_the_stamp_of_the_last_save(self):
        """Cards at savedAt 2000, a rename with no savedAt, then cards at 1999:
        the last one is refused and the cards of 2000 stay"""
        created = self._create("Carimbo")
        path = f"{URL}/{created["id"]}"
        first = [_card("1", qty=3)]

        saved = self.client.put(
            path, json={"cards": first, "savedAt": 2000}, headers=self.player
        )
        self.assertEqual(saved.status_code, 200, saved.text)

        renamed = self.client.put(
            path, json={"name": NAME_PREFIX + "Carimbo novo"}, headers=self.player
        )
        self.assertEqual(renamed.status_code, 200, renamed.text)

        older = self.client.put(
            path, json={"cards": [_card("2")], "savedAt": 1999}, headers=self.player
        )
        self.assertEqual(older.status_code, 200, older.text)
        # The card of a screen with no `oracleName` is answered with it, null.
        kept = [{**card, "oracleName": None} for card in first]
        self.assertEqual(older.json()["cards"], kept)
        self.assertEqual(
            self.client.get(path, headers=self.player).json()["cards"], kept
        )

    def test_the_game_filter_lists_only_that_game(self):
        """Two lists of two games: ?game= brings only the one of the game"""
        magic = self._create("Filtro", "magic", headers=self.stranger)
        lorcana = self._create("Filtro", "lorcana", headers=self.stranger)

        def ids(query: str) -> list:
            response = self.client.get(f"{URL}{query}", headers=self.stranger)
            self.assertEqual(response.status_code, 200, response.text)
            return [item["id"] for item in response.json()]

        self.assertEqual(ids("?game=magic"), [magic["id"]])
        self.assertEqual(ids("?game=lorcana"), [lorcana["id"]])
        self.assertEqual(ids("?game=pokemon"), [])
        self.assertEqual(sorted(ids("")), sorted([magic["id"], lorcana["id"]]))

    def test_name_taken_in_the_game_and_free_in_another(self):
        """The same name twice in a game is 409; in another game it is fine"""
        self._create("Repetido", "magic")

        again = self.client.post(
            URL, json={"name": NAME_PREFIX + "Repetido", "game": "magic"}, headers=self.player
        )
        self.assertEqual(again.status_code, 409, again.text)
        self.assertEqual(again.json()["resultData"]["reason"], "decklist_name_taken")

        self._create("Repetido", "lorcana")

    def test_section_the_game_has_not(self):
        """A Pokémon list refuses a Side card with 422 and keeps its cards"""
        created = self._create("Pikachu", "pokemon")
        path = f"{URL}/{created["id"]}"

        refused = self.client.put(
            path, json={"cards": [_card("1"), _card("2", "side")]},
            headers=self.player,
        )
        self.assertEqual(refused.status_code, 422, refused.text)
        self.assertEqual(
            self.client.get(path, headers=self.player).json()["cards"], []
        )

    def test_a_list_of_another_player_is_not_found(self):
        """Every route by id answers 404 to another player, and the list leaves it out"""
        created = self._create("Alheio")
        path = f"{URL}/{created["id"]}"

        responses = [
            self.client.get(path, headers=self.stranger),
            self.client.put(path, json={"name": NAME_PREFIX + "x"}, headers=self.stranger),
            self.client.post(f"{path}/duplicate", headers=self.stranger),
            self.client.delete(path, headers=self.stranger),
        ]

        self.assertEqual([r.status_code for r in responses], [404] * 4)
        self.assertIsNone(self._summary(created["id"], headers=self.stranger))
        self.assertEqual(
            self.client.get(path, headers=self.player).json()["name"], NAME_PREFIX + "Alheio"
        )

    def test_the_fifty_first_list_is_refused(self):
        """With 50 lists the next create is 409 decklist_limit_reached"""
        _execute(
            """
            INSERT INTO saved_decklist (player_id, game, name, created_at, updated_at)
            SELECT %(player_id)s, 'magic', %(prefix)s || n, LOCALTIMESTAMP, LOCALTIMESTAMP
            FROM generate_series(1, 50) AS n
            """,
            {"player_id": self.stranger_id, "prefix": NAME_PREFIX},
        )

        refused = self.client.post(
            URL, json={"name": NAME_PREFIX + "51", "game": "magic"}, headers=self.stranger
        )

        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(refused.json()["resultData"]["reason"], "decklist_limit_reached")

    def test_an_organizer_is_refused(self):
        """An organizer account has no decklists: 403"""
        self.assertEqual(self.client.get(URL, headers=self.organizer).status_code, 403)
