"""
@module: test_registrations_decklist_repository
"""

from datetime import datetime

import pytest

from application.domain.enums.decklist_section import DecklistSection
from application.domain.enums.registration_status import RegistrationStatus
from application.domain.models.decklist import Decklist, DecklistCard
from infrastructure.db.queries.decklist_queries import (
    GET_DECKLIST_BY_REGISTRATION,
    SAVE_DECKLIST,
)
from infrastructure.db.queries.registration_queries import (
    LIST_PLAYED_REGISTRATIONS_BY_PLAYER,
    LIST_REGISTRATIONS_BY_PLAYER,
    LIST_REGISTRATIONS_BY_TOURNAMENT,
    UPDATE_REGISTRATION_STATUS,
)
from infrastructure.repositories.registrations_repository import RegistrationsRepository
from utils.exceptions.common_exceptions import RepositoryException

from tests.unit.unit_support import RepositoryTestCase

NOW = datetime(2099, 10, 1, 12)

# A row as Postgres answers it: the JSONB comes back already parsed, with the
# camelCase keys the screen sent.
ROW = {
    "id": 7,
    "registration_id": 50,
    "cards": [
        {
            "apiId": "89631139",
            "name": "Blue-Eyes White Dragon",
            "imageUrl": "https://images.ygoprodeck.com/images/cards/89631139.jpg",
            "section": "extra",
            "qty": 2,
        }
    ],
    "submitted_at": None,
    "updated_at": NOW,
}

CARD = DecklistCard(
    api_id="89631139",
    name="Blue-Eyes White Dragon",
    image_url="https://images.ygoprodeck.com/images/cards/89631139.jpg",
    section=DecklistSection.EXTRA,
    qty=2,
)


class TestRegistrationsDecklistRepository(RepositoryTestCase):
    """The decklist reads and writes of RegistrationsRepository"""

    repository = RegistrationsRepository

    def _decklist(self, **overrides) -> Decklist:
        """The list a save hands the repository."""
        data = {"registration_id": 50, "cards": [CARD], "updated_at": NOW}
        data.update(overrides)
        return Decklist(**data)

    def test_get_decklist_builds_the_cards(self):
        """The camelCase items of the JSONB become the domain cards"""
        self._cursor_mock.fetchone.return_value = ROW

        result = self.sut.get_decklist(registration_id=50)

        self.assertEqual(result.cards, [CARD])
        self.assertEqual(result.registration_id, 50)
        self.assertEqual(
            self._executed(GET_DECKLIST_BY_REGISTRATION), [{"registration_id": 50}]
        )
        self._conn_mock.commit.assert_not_called()

    def test_get_decklist_not_found(self):
        """A registration with no list answers None"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.get_decklist(registration_id=50))

    def test_get_decklist_failure(self):
        """A failed read is wrapped"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.get_decklist(registration_id=50)

    def test_save_decklist_draft_writes_only_the_list(self):
        """A draft is an upsert of the list, stored with the camelCase keys,
        and the registration is left alone"""
        self._cursor_mock.fetchone.return_value = ROW

        result = self.sut.save_decklist(self._decklist())

        self.assertEqual(result.cards, [CARD])
        self.assertEqual(self._queries(), [SAVE_DECKLIST, GET_DECKLIST_BY_REGISTRATION])
        params = self._executed(SAVE_DECKLIST)[0]
        self.assertEqual(params["registration_id"], 50)
        self.assertEqual(params["cards"].adapted, [ROW["cards"][0]])
        self.assertIsNone(params["submitted_at"])
        self.assertEqual(params["updated_at"], NOW)
        self.assertIsNone(params["client_saved_at"])
        self._conn_mock.commit.assert_called_once()

    def test_save_decklist_writes_the_saved_at(self):
        """The browser clock of the draft goes to client_saved_at"""
        self._cursor_mock.fetchone.return_value = {**ROW, "client_saved_at": 200}

        result = self.sut.save_decklist(self._decklist(client_saved_at=200))

        self.assertEqual(self._executed(SAVE_DECKLIST)[0]["client_saved_at"], 200)
        self.assertEqual(result.client_saved_at, 200)

    def test_save_decklist_skips_an_older_draft(self):
        """The upsert lands only with no stamp on either side or a newer one,
        keeps the stored stamp on an unstamped write, and the stored row is
        read back either way (checked against Postgres on 23/10/2026)"""
        self.assertIn(
            "client_saved_at = COALESCE(EXCLUDED.client_saved_at, decklist.client_saved_at)",
            SAVE_DECKLIST,
        )
        self.assertIn(
            """WHERE EXCLUDED.client_saved_at IS NULL
       OR decklist.client_saved_at IS NULL
       OR decklist.client_saved_at < EXCLUDED.client_saved_at""",
            SAVE_DECKLIST,
        )
        self.assertIn("client_saved_at", GET_DECKLIST_BY_REGISTRATION)

    def test_save_decklist_with_a_status_moves_the_registration_in_one_commit(self):
        """Sending writes the list and confirms the registration together"""
        self._cursor_mock.fetchone.return_value = ROW

        self.sut.save_decklist(
            self._decklist(submitted_at=NOW), status=RegistrationStatus.CONFIRMED
        )

        self.assertEqual(
            self._queries(),
            [SAVE_DECKLIST, UPDATE_REGISTRATION_STATUS, GET_DECKLIST_BY_REGISTRATION],
        )
        self.assertEqual(
            self._executed(UPDATE_REGISTRATION_STATUS),
            [{"id": 50, "status": "confirmed", "held_until": None}],
        )
        self.assertEqual(self._executed(SAVE_DECKLIST)[0]["submitted_at"], NOW)
        self._conn_mock.commit.assert_called_once()

    def test_save_decklist_keeps_a_sent_date_on_a_later_draft(self):
        """The upsert never clears submitted_at: a confirmed player's draft
        stays the list that confirmed them"""
        self.assertIn(
            "COALESCE(EXCLUDED.submitted_at, decklist.submitted_at)", SAVE_DECKLIST
        )
        self.assertIn("ON CONFLICT (registration_id)", SAVE_DECKLIST)

    def test_save_decklist_failure_rolls_back(self):
        """A failed write undoes both writes and frees the locks"""
        self._cursor_mock.execute.side_effect = Exception("boom")

        with self.assertRaises(RepositoryException):
            self.sut.save_decklist(self._decklist(), status=RegistrationStatus.CONFIRMED)

        self._conn_mock.rollback.assert_called_once()
        self._conn_mock.commit.assert_not_called()


@pytest.mark.usefixtures("player_registration_row")
class TestMyRegistrationsDecklistSummary(RepositoryTestCase):
    """The decklist summary the list of a player's own registrations carries"""

    repository = RegistrationsRepository

    def _listed(self, **decklist_columns):
        """List one registration whose row carries these decklist columns."""
        self._cursor_mock.fetchall.return_value = [
            {**self.player_registration_row, **decklist_columns}
        ]

        return self.sut.list_by_player(player_id=40)[0]

    def test_a_saved_list_becomes_the_summary(self):
        """The joined columns become the summary, sent or not"""
        result = self._listed(
            decklist_id=7,
            decklist_card_count=41,
            decklist_updated_at=NOW,
            decklist_submitted_at=None,
        )

        self.assertEqual(result.decklist.card_count, 41)
        self.assertEqual(result.decklist.updated_at, NOW)
        self.assertIsNone(result.decklist.submitted_at)

    def test_no_list_is_none(self):
        """The LEFT JOIN found nothing: no summary, whatever the count says"""
        result = self._listed(
            decklist_id=None,
            decklist_card_count=0,
            decklist_updated_at=None,
            decklist_submitted_at=None,
        )

        self.assertIsNone(result.decklist)

    def test_the_public_history_has_no_list(self):
        """The played history shares the build and has no decklist column"""
        self._cursor_mock.fetchall.return_value = [self.player_registration_row]

        result = self.sut.list_played_by_player(player_id=40, limit=5)[0]

        self.assertIsNone(result.decklist)

    def test_only_the_own_list_joins_the_decklist(self):
        """One LEFT JOIN in the same read, the count over the copies of every
        section; the public history does not read the lists of anybody"""
        self.assertIn("LEFT JOIN decklist d", LIST_REGISTRATIONS_BY_PLAYER)
        self.assertIn("ON d.registration_id = r.id", LIST_REGISTRATIONS_BY_PLAYER)
        self.assertIn(
            "SUM((card ->> 'qty')::int)", LIST_REGISTRATIONS_BY_PLAYER
        )
        self.assertIn("jsonb_array_elements(d.cards)", LIST_REGISTRATIONS_BY_PLAYER)
        self.assertNotIn("JOIN decklist", LIST_PLAYED_REGISTRATIONS_BY_PLAYER)


@pytest.mark.usefixtures("registration_row")
class TestOrganizerListDecklistSent(RepositoryTestCase):
    """The organizer listing says when each list was sent"""

    repository = RegistrationsRepository

    def test_the_sent_date_reaches_the_registration(self):
        """The joined column fills decklist_submitted_at; null stays None"""
        self._cursor_mock.fetchall.return_value = [
            {**self.registration_row, "decklist_submitted_at": NOW},
            {**self.registration_row, "id": 51, "decklist_submitted_at": None},
        ]

        result = self.sut.list_by_tournament(tournament_id=30)

        self.assertEqual([r.decklist_submitted_at for r in result], [NOW, None])

    def test_the_listing_joins_the_decklist_once_and_left(self):
        """Same statement, a LEFT JOIN so nobody without a list falls out"""
        self.assertIn("LEFT JOIN decklist sent", LIST_REGISTRATIONS_BY_TOURNAMENT)
        self.assertIn("ON sent.registration_id = r.id", LIST_REGISTRATIONS_BY_TOURNAMENT)
        self.assertIn(
            "sent.submitted_at AS decklist_submitted_at", LIST_REGISTRATIONS_BY_TOURNAMENT
        )
        self.assertEqual(LIST_REGISTRATIONS_BY_TOURNAMENT.count("JOIN decklist"), 1)
