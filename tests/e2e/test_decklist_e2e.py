"""
@module e2e.test_decklist_e2e

End-to-end of the decklist a player owes after signing up: saving a draft,
sending it, which confirms the registration, and the deadline ten minutes
before the start. Real app, real database, no mocks; skips when there is no
Postgres or the database has not got changeSet 036.
"""

import gc
import unittest
from datetime import timedelta

from fastapi.testclient import TestClient

from main import app
from utils.sql_db_utils import DbUtils

from tests.e2e.e2e_support import (
    STRANGER_EMAIL,
    E2ETestCase,
    auth_header,
    create_stranger_organizer,
    delete_stranger_organizer,
    purge_tournament,
    reschedule,
    table_exists,
)

HAS_DECKLIST_TABLE = table_exists("decklist")

# Real Magic cards, since the tournaments of this suite are Magic and a sent list
# is checked against its format: basic lands are legal in every one of them.
CARD = {
    "apiId": "2e781bfd-f8cb-4d20-b977-4359f3a21311",
    "name": "Forest",
    "imageUrl": "https://cards.scryfall.io/normal/front/2/e/"
    "2e781bfd-f8cb-4d20-b977-4359f3a21311.jpg",
    "section": "main",
    # 60 copies is the minimum of the Main of Magic, so a list of this card
    # alone can be sent.
    "qty": 60,
}
SIDE_CARD = {
    **CARD,
    "apiId": "1335d293-3dd2-4f13-bd2c-22181f4528ee",
    "name": "Island",
    "imageUrl": "https://cards.scryfall.io/normal/front/1/3/"
    "1335d293-3dd2-4f13-bd2c-22181f4528ee.jpg",
    "section": "side",
    "qty": 1,
}


def _shape(cards: list[dict]) -> list[tuple]:
    """What a list is made of, apart from the name and the picture: those are the
    server's (the card cache decides them, and the picture turns into our own
    address once it is downloaded), so a test must not depend on them."""
    return [(card["apiId"], card["section"], card["qty"]) for card in cards]


def _summary(decklist: dict) -> tuple:
    """A decklist answer without the pictures: registration, cards and dates."""
    return (
        decklist["registrationId"],
        _shape(decklist["cards"]),
        decklist["submittedAt"],
        decklist["updatedAt"],
    )


class _ReleasingClient(TestClient):
    """A test client that lets go of the connections of each request.

    shortcut: every repository of a request opens a connection that only the
    garbage collector closes (17 on a refused send), and a few requests in a
    row reached the 100 clients of Postgres; the E2ETestCase collects once
    per test, this once per request. Drop it when the API closes its
    connections per request.
    """

    def request(self, *args, **kwargs):  # pylint: disable=arguments-differ
        """Send the request, then collect the repositories it left behind."""
        response = super().request(*args, **kwargs)
        gc.collect()

        return response


@unittest.skipUnless(HAS_DECKLIST_TABLE, "needs a live database with changeSet 036 applied")
class TestDecklistE2E(E2ETestCase):
    """The three decklist routes of the player"""

    def setUp(self):
        # Opened before any request, so the purge of the tournament never
        # depends on a connection the requests may have used up. Closed last.
        self.reserved = DbUtils.connect()
        self.addCleanup(self.reserved.close)
        super().setUp()
        self.client = _ReleasingClient(app)

    def _purge_tournament(self) -> None:
        """Delete the tournament of this test on the reserved connection, and
        fail the test when it is still there."""
        if self.tournament_id:
            self._purge(self.tournament_id)

    def _purge(self, tournament_id: int) -> None:
        """Delete a tournament on the reserved connection, loudly."""
        gc.collect()
        purge_tournament(tournament_id, connection=self.reserved)

        with self.reserved.cursor() as cur:
            cur.execute("SELECT 1 FROM tournament WHERE id = %(id)s", {"id": tournament_id})
            left = cur.fetchone()

        assert left is None, f"tournament {tournament_id} was not deleted"

    def _url(self, suffix: str = "") -> str:
        """Route of the decklist of the seeded player in the test tournament."""
        return f"/tournaments/{self.tournament_id}/registrations/me/decklist{suffix}"

    def _owing_player(self) -> dict:
        """Sign the seeded player up for a tournament that asks for a list, and pay.

        Paid and not free: the seeded store has a monthly quota of free
        tournaments, shared with whoever uses the development database.
        """
        self.tournament_id = self.open_tournament(requiresDecklist=True)
        self.seat_player()
        registration = self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        ).json()
        self.assertEqual(registration["status"], "requires_decklist")

        return registration

    def _status(self) -> str:
        """Status of the registration, as the player reads it."""
        return self.client.get(
            f"/tournaments/{self.tournament_id}/registrations/me", headers=self.player
        ).json()["status"]

    def test_draft_then_send_confirms_the_registration(self):
        """Empty at first, a draft moves nothing, sending the draft confirms"""
        owing = self._owing_player()

        empty = self.client.get(self._url(), headers=self.player)
        self.assertEqual(empty.status_code, 200, empty.text)
        self.assertEqual(
            empty.json(),
            {"registrationId": owing["id"], "cards": [], "submittedAt": None, "updatedAt": None},
        )

        draft = self.client.put(self._url(), json={"cards": [CARD]}, headers=self.player)
        self.assertEqual(draft.status_code, 200, draft.text)
        self.assertIsNone(draft.json()["submittedAt"])
        self.assertEqual(self._status(), "requires_decklist")

        sent = self.client.post(self._url("/submit"), headers=self.player)
        self.assertEqual(sent.status_code, 200, sent.text)
        self.assertEqual(_shape(sent.json()["cards"]), _shape([CARD]))
        self.assertIsNotNone(sent.json()["submittedAt"])
        self.assertEqual(self._status(), "confirmed")

    def test_my_registrations_card_shows_the_draft(self):
        """The list of my registrations says how many cards are saved and when"""
        owing = self._owing_player()

        def card() -> dict:
            items = self.client.get("/players/me/registrations", headers=self.player).json()
            return next(item for item in items["items"] if item["id"] == owing["id"])

        self.assertIsNone(card()["decklist"])

        draft = self.client.put(
            self._url(), json={"cards": [CARD, SIDE_CARD]}, headers=self.player
        )
        self.assertEqual(draft.status_code, 200, draft.text)

        self.assertEqual(
            card()["decklist"],
            {"cardCount": 61, "updatedAt": draft.json()["updatedAt"], "submittedAt": None},
        )

    def test_editing_after_sending_keeps_the_seat_confirmed(self):
        """A confirmed player cannot save a draft over the sent list (409
        decklist_already_sent, list untouched) and changes it by sending again"""
        self._owing_player()
        first = self.client.post(
            self._url("/submit"), json={"cards": [CARD]}, headers=self.player
        )
        self.assertEqual(first.status_code, 200, first.text)

        refused = self.client.put(
            self._url(), json={"cards": [CARD, SIDE_CARD]}, headers=self.player
        )
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(refused.json()["resultData"]["reason"], "decklist_already_sent")
        self.assertEqual(
            _summary(self.client.get(self._url(), headers=self.player).json()),
            _summary(first.json()),
        )

        again = self.client.post(
            self._url("/submit"), json={"cards": [SIDE_CARD, CARD]}, headers=self.player
        )
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(_shape(again.json()["cards"]), _shape([SIDE_CARD, CARD]))
        self.assertEqual(self._status(), "confirmed")

    def test_writes_refuse_after_the_deadline_and_the_read_does_not(self):
        """Nine minutes before the start the list is closed to saving and
        sending (409 decklist_closed) and still read back, read-only"""
        self._owing_player()
        saved = self.client.put(self._url(), json={"cards": [CARD]}, headers=self.player)
        self.assertEqual(saved.status_code, 200, saved.text)
        reschedule(
            self.tournament_id,
            starts_in=timedelta(minutes=9),
            ends_in=timedelta(hours=6),
            closes_in=timedelta(minutes=5),
        )

        responses = [
            self.client.put(self._url(), json={"cards": [CARD]}, headers=self.player),
            self.client.post(self._url("/submit"), json={"cards": [CARD]}, headers=self.player),
        ]

        self.assertEqual([r.status_code for r in responses], [409] * 2)
        self.assertEqual(
            [r.json()["resultData"]["reason"] for r in responses], ["decklist_closed"] * 2
        )
        self.assertEqual(self._status(), "requires_decklist")

        read = self.client.get(self._url(), headers=self.player)
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(_shape(read.json()["cards"]), _shape([CARD]))

    def test_sending_a_small_main_deck_is_refused(self):
        """An empty list, only a side deck, or a Main one copy under the 60 of
        Magic does not confirm: 409 decklist_too_small with the numbers"""
        self._owing_player()

        for cards, current in (([], 0), ([SIDE_CARD], 0), ([{**CARD, "qty": 59}, SIDE_CARD], 59)):
            with self.subTest(cards=cards):
                refused = self.client.post(
                    self._url("/submit"), json={"cards": cards}, headers=self.player
                )

                self.assertEqual(refused.status_code, 409, refused.text)
                self.assertEqual(refused.json()["resultData"]["reason"], "decklist_too_small")
                self.assertEqual(
                    refused.json()["resultData"]["details"], {"minimum": 60, "current": current}
                )

        self.assertEqual(self._status(), "requires_decklist")

    def test_an_older_draft_arriving_last_is_ignored(self):
        """savedAt 200, then a late savedAt 100: the database keeps the list of
        200, and the late save is answered with it"""
        self._owing_player()
        newer = [CARD, SIDE_CARD]

        first = self.client.put(
            self._url(), json={"cards": newer, "savedAt": 200}, headers=self.player
        )
        late = self.client.put(
            self._url(), json={"cards": [CARD], "savedAt": 100}, headers=self.player
        )

        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(late.status_code, 200, late.text)
        self.assertEqual(_summary(late.json()), _summary(first.json()))
        stored = self.client.get(self._url(), headers=self.player).json()
        self.assertEqual(_shape(stored["cards"]), _shape(newer))

    def test_a_tournament_without_decklist_takes_none(self):
        """A confirmed player in a tournament that asks for no list gets 409"""
        self.tournament_id = self.open_tournament()
        self.seat_player()
        self.assertEqual(self._status(), "confirmed")

        refused = self.client.get(self._url(), headers=self.player)

        self.assertEqual(refused.status_code, 409, refused.text)

    def test_a_malformed_card_is_refused(self):
        """A hundred copies of a card, an image that is not https, or a section
        the game of the tournament (Magic) has not, are refused before anything
        is stored"""
        self._owing_player()

        for card in (
            {**CARD, "qty": 100},
            {**CARD, "imageUrl": "javascript:alert(1)"},
            {**CARD, "section": "extra"},
        ):
            with self.subTest(card=card):
                refused = self.client.put(
                    self._url(), json={"cards": [card]}, headers=self.player
                )

                self.assertEqual(refused.status_code, 422, refused.text)
        self.assertEqual(self.client.get(self._url(), headers=self.player).json()["cards"], [])

    def _organizer_url(self, registration_id: int, tournament_id: int = None) -> str:
        """Organizer route of the decklist of one registration."""
        tournament_id = tournament_id or self.tournament_id
        return (
            f"/organizers/me/tournaments/{tournament_id}"
            f"/registrations/{registration_id}/decklist"
        )

    def _listed_sent_at(self, registration_id: int):
        """decklistSubmittedAt of one row of the organizer listing."""
        rows = self.client.get(
            f"/organizers/me/tournaments/{self.tournament_id}/registrations",
            headers=self.organizer,
        ).json()
        return next(row for row in rows if row["id"] == registration_id)["decklistSubmittedAt"]

    def test_the_organizer_reads_only_the_sent_list(self):
        """A draft is the player's (404 decklist_not_sent); once sent, the
        organizer reads it as the player does, and the listing dates it"""
        owing = self._owing_player()
        draft = self.client.put(self._url(), json={"cards": [CARD]}, headers=self.player)
        self.assertEqual(draft.status_code, 200, draft.text)

        hidden = self.client.get(self._organizer_url(owing["id"]), headers=self.organizer)
        self.assertEqual(hidden.status_code, 404, hidden.text)
        self.assertEqual(hidden.json()["resultData"]["reason"], "decklist_not_sent")
        self.assertIsNone(self._listed_sent_at(owing["id"]))

        sent = self.client.post(self._url("/submit"), headers=self.player)
        self.assertEqual(sent.status_code, 200, sent.text)

        read = self.client.get(self._organizer_url(owing["id"]), headers=self.organizer)
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(_summary(read.json()), _summary(sent.json()))
        self.assertEqual(self._listed_sent_at(owing["id"]), sent.json()["submittedAt"])

    def test_nobody_else_reads_the_list(self):
        """Another organizer, or another tournament in the path: plain 404"""
        owing = self._owing_player()
        sent = self.client.post(
            self._url("/submit"), json={"cards": [CARD]}, headers=self.player
        )
        self.assertEqual(sent.status_code, 200, sent.text)

        create_stranger_organizer()
        self.addCleanup(delete_stranger_organizer)
        stranger = self.client.get(
            self._organizer_url(owing["id"]), headers=auth_header(STRANGER_EMAIL)
        )
        self.assertEqual(stranger.status_code, 404, stranger.text)

        other_id = self.open_tournament(requiresDecklist=True)
        self.addCleanup(self._purge, other_id)
        crossed = self.client.get(
            self._organizer_url(owing["id"], tournament_id=other_id), headers=self.organizer
        )
        self.assertEqual(crossed.status_code, 404, crossed.text)
        self.assertNotIn("reason", crossed.json()["resultData"])
