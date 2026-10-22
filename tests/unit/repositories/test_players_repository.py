"""
@module: test_players_repository
"""

from unittest import TestCase
from unittest.mock import MagicMock

from application.domain.enums.card_game import CardGame
from application.domain.models.user import User
from infrastructure.db.queries.player_queries import (
    ADD_PLAYER_RESULT,
    CREATE_PLAYER,
    GET_PLAYER_BY_ID,
    GET_PLAYER_POSITION,
    LIST_RANKING,
    SEARCH_PLAYERS_BY_NAME,
)
from infrastructure.db.queries.registration_queries import (
    ACTIVE_REGISTRATION_STATUSES,
    LIST_PLAYED_REGISTRATIONS_BY_PLAYER,
)
from infrastructure.repositories.players_repository import PlayersRepository
from utils.exceptions.common_exceptions import RepositoryException

RANKING_ROW = {
    "position": 1,
    "player_id": 2,
    "name": "Daniel Zieppe",
    "score": 400,
    "wins": 2,
}


class TestListRanking(TestCase):
    """The ranking is summed by the database, filters and all"""

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock
        self._cursor_mock.fetchall.return_value = [RANKING_ROW]

        self.sut = PlayersRepository(connection=self._conn_mock)

    def _params(self) -> dict:
        """The parameters the cursor was handed."""
        return self._cursor_mock.execute.call_args.args[1]

    def test_no_row_of_the_ranking_carries_a_coin_balance(self):
        """The query does not select coins, so no row can leak one"""
        entries = self.sut.list_ranking(limit=100)

        self.assertNotIn("coins", entries[0].model_dump())
        self.assertEqual(entries[0].score, 400)

    def test_no_filter_sends_two_nulls(self):
        """The overall ranking is the filtered query with nothing to filter"""
        self.sut.list_ranking(limit=100)

        self.assertEqual(
            self._params(), {"limit": 100, "game": None, "state": None}
        )

    def test_the_game_travels_as_its_value_and_not_as_an_enum(self):
        """The column holds the string, so the driver must be handed one"""
        self.sut.list_ranking(limit=100, game=CardGame.MAGIC)

        self.assertEqual(self._params()["game"], "magic")
        self.assertIsInstance(self._params()["game"], str)

    def test_the_state_travels_as_it_arrived(self):
        """The two letters are compared against the address of the store"""
        self.sut.list_ranking(limit=100, state="RS")

        self.assertEqual(self._params()["state"], "RS")

    def test_an_empty_ranking_is_an_empty_list(self):
        """Nobody has scored in that game yet, which is not an error"""
        self._cursor_mock.fetchall.return_value = []

        self.assertEqual(self.sut.list_ranking(limit=100), [])

    def test_list_ranking_exception(self):
        """A failed query is a RepositoryException and never a 500 of its own"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.list_ranking(limit=100)


class TestGetPosition(TestCase):
    """The position a player reads about themselves"""

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock

        self.sut = PlayersRepository(connection=self._conn_mock)

    def test_the_position_is_counted_over_the_unfiltered_ranking(self):
        """Their own screen shows one position, not one per game"""
        self._cursor_mock.fetchone.return_value = {"position": 3}

        position = self.sut.get_position(player_id=4)

        self.assertEqual(position, 3)
        self.assertEqual(
            self._cursor_mock.execute.call_args.args[1],
            {"player_id": 4, "game": None, "state": None},
        )

    def test_a_game_narrows_the_position_to_that_ranking(self):
        """The profile prints a place per game, and each one is the place the
        ranking shows with that filter on. The same statement answers both, so
        there is no second way of counting for them to disagree about."""
        self._cursor_mock.fetchone.return_value = {"position": 12}

        position = self.sut.get_position(player_id=4, game=CardGame.YUGIOH)

        self.assertEqual(position, 12)
        self.assertEqual(
            self._cursor_mock.execute.call_args.args[1],
            {"player_id": 4, "game": "yugioh", "state": None},
        )

    def test_the_game_of_a_position_travels_as_its_value(self):
        """The column holds the string, and psycopg2 would otherwise send the
        Python repr of the StrEnum member and match nothing at all"""
        self._cursor_mock.fetchone.return_value = {"position": 1}

        self.sut.get_position(player_id=4, game=CardGame.MAGIC)

        game = self._cursor_mock.execute.call_args.args[1]["game"]
        self.assertEqual(game, "magic")
        self.assertIsInstance(game, str)

    def test_a_player_who_has_not_scored_has_no_position(self):
        """The ranking lists who has points, so there is no place to report"""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.get_position(player_id=4))

    def test_get_position_exception(self):
        """A failed query is a RepositoryException"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.get_position(player_id=4)


class TestListPositions(TestCase):
    """Every slice of the ranking a profile prints, read from the ranking"""

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock

        self.sut = PlayersRepository(connection=self._conn_mock)

    def _games_asked(self) -> list:
        """The `game` parameter of every statement the cursor was handed."""
        return [call.args[1]["game"] for call in self._cursor_mock.execute.call_args_list]

    def test_the_overall_slice_comes_first_and_carries_no_game(self):
        """The page reads "Geral #1" before any game, and the overall slice is
        the ranking with nothing filtered: the same query answers it, which is
        why it is a row of this list and not a different kind of number."""
        self._cursor_mock.fetchone.return_value = {"position": 1}

        positions = self.sut.list_positions(player_id=4)

        self.assertIsNone(positions[0].game)
        self.assertEqual(positions[0].position, 1)
        self.assertIsNone(self._games_asked()[0])

    def test_every_game_is_asked_and_only_the_answered_ones_are_listed(self):
        """A player with points in Magic alone must not appear in the Pokémon
        standings, and the ranking is what decides that: it answers nothing
        for a slice the player has no points in, exactly as the table leaves
        them out. Filtering here would be a second rule about who is ranked."""
        self._cursor_mock.fetchone.side_effect = [
            {"position": 3},
            None,
            None,
            {"position": 1},
            None,
            None,
            None,
        ]

        positions = self.sut.list_positions(player_id=4)

        self.assertEqual(
            [(slice_.game, slice_.position) for slice_ in positions],
            [(None, 3), (CardGame.MAGIC, 1)],
        )
        self.assertEqual(
            self._games_asked(),
            [None, "pokemon", "yugioh", "magic", "one_piece", "riftbound", "lorcana"],
        )

    def test_a_player_on_zero_is_in_no_slice_at_all(self):
        """Nobody on zero is in the ranking, filtered or not, and an empty
        list is what the profile needs to say "no points yet"."""
        self._cursor_mock.fetchone.return_value = None

        self.assertEqual(self.sut.list_positions(player_id=4), [])

    def test_list_positions_exception(self):
        """A failed query is a RepositoryException, not a half-read list"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.list_positions(player_id=4)


class TestRankingQueries(TestCase):
    """What the statements promise, which no mocked cursor can show"""

    def test_the_ranking_sums_the_awards_and_not_the_cached_total(self):
        """A single total on the player could never be sliced by game"""
        self.assertIn("SUM(r.points_awarded) AS score", LIST_RANKING)
        self.assertNotIn("FROM player\n", LIST_RANKING)

    def test_the_ranking_statement_never_touches_the_coins(self):
        """Neither selected nor summed: a public table has no balance"""
        self.assertNotIn("coins", LIST_RANKING)

    def test_the_ranking_joins_what_the_filters_need(self):
        """The game is on the tournament, the state on the store address"""
        self.assertIn("JOIN tournament t", LIST_RANKING)
        self.assertIn("JOIN company c", LIST_RANKING)
        self.assertIn("JOIN address a", LIST_RANKING)

    def test_both_filters_are_optional_in_the_same_statement(self):
        """One query serves the filtered and the unfiltered ranking"""
        self.assertIn("(%(game)s IS NULL OR t.game = %(game)s)", LIST_RANKING)
        self.assertIn("(%(state)s IS NULL OR a.state = %(state)s)", LIST_RANKING)

    def test_only_finished_tournaments_are_counted(self):
        """An award can only exist on one, and the filter keeps it that way"""
        self.assertIn("WHERE t.status = 'finished'", LIST_RANKING)

    def test_a_player_on_zero_is_not_listed(self):
        """With a filter on, "zero" means zero there, hence the HAVING"""
        self.assertIn("HAVING SUM(r.points_awarded) > 0", LIST_RANKING)

    def test_only_registrations_that_really_played_are_counted(self):
        """A seat given back was never disputed, so it pays nothing. Without
        this filter, cancelling out of a tournament was a way of keeping its
        points: the ranking went on paying for an afternoon the player did not
        play, and no amount of cancelling could ever take the points back."""
        self.assertIn(
            f"AND r.status IN {ACTIVE_REGISTRATION_STATUSES}", LIST_RANKING
        )

    def test_the_ranking_and_the_public_history_share_one_criterion(self):
        """Both reads look at the same registrations, and each used to spell
        the list of statuses out for itself, which is how only one of them
        ended up filtering: a tournament a player cancelled disappeared from
        their public history and kept scoring in the table. One constant now,
        so the two cannot drift apart again."""
        self.assertIn(ACTIVE_REGISTRATION_STATUSES, LIST_RANKING)
        self.assertIn(
            ACTIVE_REGISTRATION_STATUSES, LIST_PLAYED_REGISTRATIONS_BY_PLAYER
        )

    def test_the_status_filter_decides_the_points_the_wins_and_the_listing(self):
        """It sits in the WHERE and not beside the SUM, so one filter governs
        all three answers of the statement: the total, the wins counted by the
        FILTER, and the HAVING that drops a player whose only closed
        tournament was cancelled."""
        self.assertLess(
            LIST_RANKING.index(f"r.status IN {ACTIVE_REGISTRATION_STATUSES}"),
            LIST_RANKING.index("GROUP BY"),
        )

    def test_the_wins_of_a_row_are_counted_over_the_same_rows(self):
        """A win outside the filter is not a win inside it"""
        self.assertIn("COUNT(*) FILTER (WHERE r.placement = 1) AS wins", LIST_RANKING)

    def test_the_position_is_counted_over_the_same_source_as_the_listing(self):
        """Otherwise a player would read a place the table does not show"""
        self.assertIn("SUM(r.points_awarded) AS score", GET_PLAYER_POSITION)
        self.assertIn(
            f"AND r.status IN {ACTIVE_REGISTRATION_STATUSES}", GET_PLAYER_POSITION
        )
        self.assertIn(
            "ORDER BY totals.score DESC, totals.wins DESC, totals.player_id ASC",
            GET_PLAYER_POSITION,
        )

    def test_the_cached_totals_are_only_ever_added_to(self):
        """They are a cache of the awards, kept by the closing transaction"""
        self.assertIn("score = score + %(points)s", ADD_PLAYER_RESULT)
        self.assertIn("coins = coins + %(coins)s", ADD_PLAYER_RESULT)


class TestGetPlayerById(TestCase):
    """Reading one player by id, for the profile anyone can open"""

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock

        self.sut = PlayersRepository(connection=self._conn_mock)

    def test_the_player_is_read_by_id(self):
        """The profile is opened by the id the ranking reports, not by the
        account behind it: a visitor has no way to know the user id."""
        self._cursor_mock.fetchone.return_value = {
            "id": 2,
            "user_id": 7,
            "name": "Daniel Zieppe",
            "score": 800,
            "wins": 4,
        }

        player = self.sut.get_by_id(player_id=2)

        self.assertEqual(player.id, 2)
        self.assertEqual(player.score, 800)
        self.assertEqual(player.wins, 4)
        self.assertEqual(
            self._cursor_mock.execute.call_args.args[1], {"id": 2}
        )

    def test_the_query_never_reads_contact_data_or_the_balance(self):
        """What is never selected cannot be published by a careless mapper.
        This read feeds a page served without a login, and the player row
        holds the e-mail, the phone and the coin balance next to the score."""
        self.assertNotIn("email", GET_PLAYER_BY_ID)
        self.assertNotIn("phone", GET_PLAYER_BY_ID)
        self.assertNotIn("coins", GET_PLAYER_BY_ID)

    def test_an_unknown_id_answers_nothing(self):
        """The id comes from a URL, so any number can arrive. None is what
        lets the service answer 404 instead of inventing a profile."""
        self._cursor_mock.fetchone.return_value = None

        self.assertIsNone(self.sut.get_by_id(player_id=999))

    def test_a_database_error_surfaces_as_a_repository_exception(self):
        """Nothing below the repository should see a driver error"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.get_by_id(player_id=2)


class TestSearchPlayersByName(TestCase):
    """Finding a player by a piece of their name, without a login"""

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock
        self._cursor_mock.fetchall.return_value = [
            {"player_id": 2, "name": "Daniel Zieppe", "score": 800, "position": 1}
        ]

        self.sut = PlayersRepository(connection=self._conn_mock)

    def _params(self) -> dict:
        """The parameters the cursor was handed."""
        return self._cursor_mock.execute.call_args.args[1]

    def test_the_typed_text_becomes_a_contains_pattern(self):
        """Somebody typing "dan" is looking for Daniel, not for a player
        called exactly "dan": the box is a search and not a lookup."""
        self.sut.search_by_name(term="dan", limit=10)

        self.assertEqual(self._params()["pattern"], "%dan%")
        self.assertEqual(self._params()["limit"], 10)

    def test_the_match_ignores_case(self):
        """Whoever types into a navbar does not capitalise, and the stored
        name does. ILIKE is what makes the two meet, in the query rather than
        by lowercasing a column on every row."""
        self.assertIn("ILIKE", SEARCH_PLAYERS_BY_NAME)

    def test_a_wildcard_typed_by_hand_is_searched_for_literally(self):
        """`%` and `_` are LIKE wildcards, so a single `%` would match every
        player on the platform and make the minimum length meaningless. The
        escaping is what keeps the pattern under the API's control."""
        self.sut.search_by_name(term="100%_a", limit=10)

        self.assertEqual(self._params()["pattern"], r"%100\%\_a%")

    def test_a_player_who_never_scored_is_still_found(self):
        """They exist and they have a profile, and the search box is the only
        way anybody will reach it. An inner join on the ranking totals would
        hide every newcomer, so the join has to be a LEFT one."""
        self._cursor_mock.fetchall.return_value = [
            {"player_id": 9, "name": "Novato", "score": 0, "position": None}
        ]

        results = self.sut.search_by_name(term="nov", limit=10)

        self.assertEqual(results[0].player_id, 9)
        self.assertIsNone(results[0].position)
        self.assertIn("LEFT JOIN", SEARCH_PLAYERS_BY_NAME)

    def test_the_query_never_reads_contact_data_or_the_balance(self):
        """What is never selected cannot be published by a careless mapper,
        and this query feeds an answer served to anyone."""
        self.assertNotIn("email", SEARCH_PLAYERS_BY_NAME)
        self.assertNotIn("phone", SEARCH_PLAYERS_BY_NAME)
        self.assertNotIn("coins", SEARCH_PLAYERS_BY_NAME)

    def test_the_position_is_asked_for_without_a_filter(self):
        """A hit is a person, not a person inside one game or one state, so
        the only position a result row can show is the overall one."""
        self.sut.search_by_name(term="dan", limit=10)

        self.assertIsNone(self._params()["game"])
        self.assertIsNone(self._params()["state"])

    def test_a_database_error_surfaces_as_a_repository_exception(self):
        """Nothing below the repository should see a driver error"""
        self._cursor_mock.execute.side_effect = Exception("DB error")

        with self.assertRaises(RepositoryException):
            self.sut.search_by_name(term="dan", limit=10)


class TestGetOrCreateByUser(TestCase):
    """The safety net that gives an account without a profile one

    The signup now creates the player profile of whoever chooses "Jogador",
    but this is what every account created before that still depends on — and
    every account created by a client that does not send the account type.
    It has to keep creating the profile on the first registration.
    """

    def setUp(self):
        self._conn_mock = MagicMock()
        self._cursor_mock = MagicMock()
        self._conn_mock.cursor.return_value.__enter__.return_value = self._cursor_mock

        self.sut = PlayersRepository(connection=self._conn_mock)
        self.user = User(
            id=7,
            name="Gilson",
            email="gilson@email.com",
            phone="555199999999",
            status=True,
        )

    def test_an_account_with_no_profile_still_gets_one(self):
        """A registration is what turns those accounts into players

        Four accounts in development have no profile at all, and no migration
        is going to give them one: they get it here, the first time they sign
        up for a tournament.
        """
        self._cursor_mock.fetchone.side_effect = [None, {"id": 42}]

        player = self.sut.get_or_create_by_user(user=self.user)

        self.assertEqual(player.id, 42)
        self.assertEqual(player.user_id, self.user.id)
        self.assertEqual(
            self._cursor_mock.execute.call_args.args[1],
            {
                "user_id": self.user.id,
                "name": self.user.name,
                "email": self.user.email,
                "phone": self.user.phone,
            },
        )
        self._conn_mock.commit.assert_called_once()

    def test_the_profile_it_creates_starts_on_zero(self):
        """A profile created mid-flight must not hand out points

        Both doors into the player table leave the totals to the column
        defaults, so it makes no difference to the ranking whether a profile
        was born at signup or at the first registration.
        """
        self._cursor_mock.fetchone.side_effect = [None, {"id": 42}]

        player = self.sut.get_or_create_by_user(user=self.user)

        self.assertEqual(player.score, 0)
        self.assertEqual(player.wins, 0)
        self.assertEqual(player.coins, 0)
        self.assertNotIn("score", CREATE_PLAYER)
        self.assertNotIn("wins", CREATE_PLAYER)
        self.assertNotIn("coins", CREATE_PLAYER)

    def test_an_account_that_already_plays_is_not_given_a_second_profile(self):
        """Signing up as a player at the door must not duplicate the row

        An account created through the new signup arrives here with a profile
        already, and every later registration goes through this method.
        """
        self._cursor_mock.fetchone.return_value = {
            "id": 42,
            "user_id": 7,
            "name": "Gilson",
            "email": "gilson@email.com",
            "phone": "555199999999",
            "score": 300,
            "wins": 1,
            "coins": 50,
        }

        player = self.sut.get_or_create_by_user(user=self.user)

        self.assertEqual(player.id, 42)
        self.assertEqual(player.score, 300)
        self._cursor_mock.execute.assert_called_once()
        self._conn_mock.commit.assert_not_called()
