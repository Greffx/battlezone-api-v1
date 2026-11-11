"""
@module: test_card_printing_clients

The calls that read one printing: a card of TCGdex by its id, the editions of
TCGdex with their codes, and a Scryfall printing by set and number.
"""

import threading
import time
from unittest import TestCase
from unittest.mock import MagicMock, patch

import requests

from application.domain.enums.card_game import CardGame
from infrastructure.clients.card_results import Pace, QueueFull
from infrastructure.clients.scryfall_client import ScryfallClient
from infrastructure.clients.tcgdex_client import TcgdexClient, TcgdexSet

SESSION = "infrastructure.clients.tcgdex_client._SESSION"
SCRYFALL_GET = "infrastructure.clients.scryfall_client.requests.get"


def _response(status_code: int, payload=None) -> MagicMock:
    """A fake requests response."""
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = payload
    # The body is read through `capped`: no declared length, and nothing left to read.
    response.headers = {}
    response.iter_content.return_value = []

    if status_code >= 400:
        response.raise_for_status.side_effect = requests.HTTPError(str(status_code))

    return response


class TestTcgdexPrintings(TestCase):
    """TCGdex: a card by its id, the editions and one edition"""

    @patch(SESSION)
    def test_get_card(self, session):
        """The card of the id in the language, with its picture"""
        session.get.return_value = _response(
            200,
            {
                "id": "me01-119",
                "name": "Determinação da Lílian",
                "image": "https://assets.tcgdex.net/pt/me/me01/119",
                "category": "Treinador",
                "set": {"name": "Megaevolução"},
            },
        )

        card = TcgdexClient().get_card("me01-119", "pt")

        self.assertEqual(
            (card.game, card.api_id, card.name, card.image_url, card.lang, card.set_name),
            (
                CardGame.POKEMON,
                "me01-119",
                "Determinação da Lílian",
                "https://assets.tcgdex.net/pt/me/me01/119/low.webp",
                "pt",
                "Megaevolução",
            ),
        )
        self.assertEqual(
            session.get.call_args.args[0], "https://api.tcgdex.net/v2/pt/cards/me01-119"
        )

    @patch(SESSION)
    def test_get_card_with_no_picture_or_missing(self, session):
        """No picture is an empty address; 404 is no card; a Pocket card is none"""
        session.get.return_value = _response(
            200, {"id": "mee-002", "name": "Fire Energy", "category": "Energy"}
        )
        self.assertEqual(TcgdexClient().get_card("mee-002").image_url, "")

        session.get.return_value = _response(404)
        self.assertIsNone(TcgdexClient().get_card("mee-010"))

        session.get.return_value = _response(
            200,
            {"id": "A1-1", "name": "Bulbasaur", "image": "https://assets.tcgdex.net/en/tcgp/A1/1"},
        )
        self.assertIsNone(TcgdexClient().get_card("A1-1"))

    @patch(SESSION)
    def test_every_call_goes_through_the_pace_and_the_session(self, session):
        """The search, its GraphQL, a card, the editions and one edition: each
        call waits for the pace of TCGdex and goes out on the kept session"""
        session.get.return_value = _response(200, [])
        session.post.return_value = _response(200, {"data": {"cards": []}})

        with patch("infrastructure.clients.tcgdex_client._PACE") as pace:
            client = TcgdexClient()
            client.search("pikachu")
            client.search("pikachu", lang="pt")
            client.list_set_ids()
            session.get.return_value = _response(404)
            client.get_card("sv06-128")
            client.get_set("sv06")

        self.assertEqual(pace.wait.call_count, 5)
        self.assertEqual(session.get.call_count + session.post.call_count, 5)

    @patch(SESSION)
    def test_two_calls_in_a_row_keep_the_pace(self, session):
        """Two cards in a row leave TCGdex at least 0.05 s apart"""
        sent = []

        def answer(*_, **__):
            sent.append(time.monotonic())
            return _response(404)

        session.get.side_effect = answer

        TcgdexClient().get_card("sv06-128")
        TcgdexClient().get_card("sv06-128", "pt")

        self.assertGreaterEqual(sent[1] - sent[0], 0.045)

    @patch(SESSION)
    def test_get_card_quotes_the_id(self, session):
        """An id with a slash stays one segment of the path"""
        session.get.return_value = _response(404)

        TcgdexClient().get_card("a/b", "pt")

        self.assertEqual(session.get.call_args.args[0], "https://api.tcgdex.net/v2/pt/cards/a%2Fb")

    @patch(SESSION)
    def test_get_card_when_the_api_fails(self, session):
        """A 500 raises"""
        session.get.return_value = _response(500)

        with self.assertRaises(requests.HTTPError):
            TcgdexClient().get_card("sv06-128")

    @patch(SESSION)
    def test_list_set_ids(self, session):
        """The ids, in the order of TCGdex"""
        session.get.return_value = _response(200, [{"id": "base1"}, {"id": "me05"}])

        self.assertEqual(TcgdexClient().list_set_ids(), ["base1", "me05"])
        self.assertEqual(session.get.call_args.args[0], "https://api.tcgdex.net/v2/en/sets")

    @patch(SESSION)
    def test_get_set(self, session):
        """The official code and the cards; an edition with no code has None"""
        session.get.return_value = _response(
            200,
            {
                "id": "mee",
                "name": "Mega Evolution Energy",
                "abbreviation": {"official": "MEE"},
                "cards": [{"id": "mee-002", "localId": "002", "name": "Fire Energy"}],
            },
        )
        self.assertEqual(
            TcgdexClient().get_set("mee"),
            TcgdexSet(
                id="mee",
                name="Mega Evolution Energy",
                code="MEE",
                cards=[("mee-002", "Fire Energy")],
            ),
        )

        session.get.return_value = _response(200, {"id": "x", "name": "X"})
        self.assertIsNone(TcgdexClient().get_set("x").code)

        session.get.return_value = _response(404)
        self.assertIsNone(TcgdexClient().get_set("nope"))


class TestScryfallPrintings(TestCase):
    """Scryfall: a printing by set and number, and a name inside a set"""

    BOLT = {
        "id": "en-1",
        "name": "Lightning Bolt",
        "set_name": "Magic 2010",
        "type_line": "Instant",
        "image_uris": {"normal": "https://cards.scryfall.io/normal/en-1.jpg"},
    }

    @patch(SCRYFALL_GET)
    def test_get_printing_in_english_and_portuguese(self, mock_get):
        """The code goes in lower case; the Portuguese one adds /pt and keeps
        the printed name with the English one beside it"""
        mock_get.return_value = _response(200, self.BOLT)
        card = ScryfallClient().get_printing("M10", "146")

        self.assertEqual((card.api_id, card.name, card.lang), ("en-1", "Lightning Bolt", "en"))
        self.assertEqual(mock_get.call_args.args[0], "https://api.scryfall.com/cards/m10/146")

        mock_get.return_value = _response(
            200, {**self.BOLT, "id": "pt-1", "printed_name": "Relâmpago"}
        )
        card = ScryfallClient().get_printing("M10", "146", "pt")

        self.assertEqual(
            (card.api_id, card.name, card.name_en, card.lang),
            ("pt-1", "Relâmpago", "Lightning Bolt", "pt"),
        )
        self.assertEqual(mock_get.call_args.args[0], "https://api.scryfall.com/cards/m10/146/pt")

    @patch(SCRYFALL_GET)
    def test_get_printing_quotes_the_number(self, mock_get):
        """The marks a number carries go quoted, as one segment of the path"""
        mock_get.return_value = _response(404)

        ScryfallClient().get_printing("M10", "146\u2605")

        self.assertEqual(
            mock_get.call_args.args[0], "https://api.scryfall.com/cards/m10/146%E2%98%85"
        )

    @patch(SCRYFALL_GET)
    def test_get_printing_of_a_number_scryfall_does_not_print(self, mock_get):
        """A dot, a slash, a question mark or a space is no number: no call,
        and the line goes by its name"""
        for number in ("12/a", "1.5", "..", "12?", "1 2", ""):
            for lang in ("en", "pt"):
                with self.subTest(number=number, lang=lang):
                    self.assertIsNone(ScryfallClient().get_printing("M10", number, lang))

        # A number it prints does call, so the silence above is the guard's.
        mock_get.return_value = _response(404)
        ScryfallClient().get_printing("M10", "1", "pt")
        self.assertEqual(
            [call.args[0] for call in mock_get.call_args_list],
            ["https://api.scryfall.com/cards/m10/1/pt"],
        )

    @patch(SCRYFALL_GET)
    def test_get_printing_takes_letters_digits_and_marks(self, mock_get):
        """146, 12a, A-12, 7\u2020 and 9\u2605 are numbers Scryfall prints"""
        mock_get.return_value = _response(404)

        for number in ("146", "12a", "A-12", "7\u2020", "9\u2605"):
            ScryfallClient().get_printing("M10", number)

        self.assertEqual(mock_get.call_count, 5)

    @patch(SCRYFALL_GET)
    def test_get_printing_missing_or_failing(self, mock_get):
        """404 is none, a 500 raises"""
        mock_get.return_value = _response(404)
        self.assertIsNone(ScryfallClient().get_printing("M10", "999", "pt"))

        mock_get.return_value = _response(500)
        with self.assertRaises(requests.HTTPError):
            ScryfallClient().get_printing("M10", "146")

    @patch(SCRYFALL_GET)
    def test_search_in_set(self, mock_get):
        """The exact English name in the set, every printing; 404 is none"""
        mock_get.return_value = _response(200, {"data": [self.BOLT]})

        [card] = ScryfallClient().search_in_set("M10", 'Lightning "Bolt"')

        self.assertEqual(card.api_id, "en-1")
        self.assertEqual(
            mock_get.call_args.kwargs["params"],
            {"q": '!"Lightning Bolt" e:m10', "unique": "prints"},
        )

        mock_get.return_value = _response(404)
        self.assertEqual(ScryfallClient().search_in_set("M10", "Nope"), [])


class TestPace(TestCase):
    """The pace shared by the calls to one API"""

    @patch("infrastructure.clients.card_results.time.sleep")
    @patch("infrastructure.clients.card_results.time.monotonic")
    def test_waits_out_the_interval(self, clock, sleep):
        """A call 0.03 s after the last sleeps the 0.07 s left; one after the
        interval does not"""
        clock.side_effect = [1000.0, 1000.03, 1000.5]
        pace = Pace(0.1)

        for _ in range(3):
            pace.wait()

        sleep.assert_called_once()
        self.assertAlmostEqual(sleep.call_args.args[0], 0.07)

    def test_two_threads_at_once_keep_the_interval(self):
        """Two waits started together from two threads are spaced too: the
        wait is measured and stamped under one lock"""
        real_clock = time.monotonic
        pace = Pace(0.1)
        barrier = threading.Barrier(2)
        passed = []

        def slow_clock() -> float:
            # A slow read hands the other thread the turn mid-measure, which is
            # where two unlocked waits would both see no wait.
            moment = real_clock()
            time.sleep(0.02)
            return moment

        def wait():
            barrier.wait()
            # The stamp the Pace wrote, not the clock once out of the lock:
            # the thread that goes first can be scheduled out after it.
            passed.append(pace.wait())

        with patch("infrastructure.clients.card_results.time.monotonic", slow_clock):
            threads = [threading.Thread(target=wait) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=5)

        first, second = sorted(passed)
        # The turns are one float apart: on Linux the sum can fall a hair under 0.1.
        self.assertGreaterEqual(second - first, 0.1 - 1e-6)


class TestPaceQueue(TestCase):
    """The turn is reserved under the lock and slept outside it, and the queue has a ceiling"""

    @patch("infrastructure.clients.card_results.time.sleep")
    @patch("infrastructure.clients.card_results.time.monotonic", return_value=1000.0)
    def test_the_turns_are_one_interval_apart_and_the_stamp_is_the_turn(self, unused_clock, sleep):
        """Five callers at the same instant take turns at 0, 0.1, 0.2... and sleep that long"""
        pace = Pace(0.1)

        stamps = [pace.wait() for _ in range(5)]

        self.assertEqual([round(s - 1000.0, 3) for s in stamps], [0.0, 0.1, 0.2, 0.3, 0.4])
        self.assertEqual([round(c.args[0], 3) for c in sleep.call_args_list], [0.1, 0.2, 0.3, 0.4])

    @patch("infrastructure.clients.card_results.time.sleep")
    @patch("infrastructure.clients.card_results.time.monotonic", return_value=1000.0)
    def test_past_the_ceiling_a_caller_is_refused_without_sleeping_or_taking_a_turn(
        self, unused_clock, sleep
    ):
        """Interval 0.7 and a ceiling of 5 s: 8 calls fit (0 to 4.9 s), the 9th is
        refused at once; the refusals do not push the line further"""
        pace = Pace(0.7, max_wait=5.0)

        granted = [pace.wait() for _ in range(8)]
        refused = 0
        for _ in range(52):
            with self.assertRaises(QueueFull):
                pace.wait()
            refused += 1

        self.assertEqual(refused, 52)
        self.assertAlmostEqual(granted[-1] - 1000.0, 4.9)
        self.assertEqual(sleep.call_count, 7)
        self.assertLessEqual(max(call.args[0] for call in sleep.call_args_list), 5.0)
        # Time passes and the line moves: a refused caller that tries later is served.
        with patch("infrastructure.clients.card_results.time.monotonic", return_value=1010.0):
            self.assertEqual(pace.wait(), 1010.0)

    @patch("infrastructure.clients.card_results.time.sleep")
    @patch("infrastructure.clients.card_results.time.monotonic", return_value=1000.0)
    def test_a_turn_exactly_at_the_ceiling_is_still_served(self, unused_clock, unused_sleep):
        """Interval 1 s and a ceiling of 2 s: the 3rd call waits exactly 2 s and is served,
        the 4th, 3 s away, is refused"""
        pace = Pace(1.0, max_wait=2.0)

        self.assertEqual([pace.wait() for _ in range(3)], [1000.0, 1001.0, 1002.0])
        with self.assertRaises(QueueFull):
            pace.wait()

    def test_the_wait_of_one_thread_does_not_hold_the_lock(self):
        """While a thread sleeps for its turn another can still take the next one"""
        pace = Pace(0.3)
        pace.wait()
        sleeping = threading.Event()
        real_sleep = time.sleep

        def slow_sleep(seconds):
            sleeping.set()
            real_sleep(seconds)

        with patch("infrastructure.clients.card_results.time.sleep", slow_sleep):
            thread = threading.Thread(target=pace.wait)
            thread.start()
            self.assertTrue(sleeping.wait(timeout=2))
            started = time.monotonic()
            # The lock is free: reserving the next turn is instant, whatever it sleeps after.
            # `with` takes no timeout, and the timeout is what proves the lock is free.
            # pylint: disable-next=protected-access,consider-using-with
            self.assertTrue(pace._lock.acquire(timeout=0.1))
            pace._lock.release()  # pylint: disable=protected-access
            self.assertLess(time.monotonic() - started, 0.1)
            thread.join(timeout=5)

    def test_sixty_threads_at_once_none_is_held_past_the_ceiling(self):
        """The searches of a crowd: some are served, the rest fail at once, nobody waits more
        than the ceiling (scaled: interval 20 ms, ceiling 100 ms)"""
        pace = Pace(0.02, max_wait=0.1)
        barrier = threading.Barrier(60)
        results = []

        def call():
            barrier.wait()
            started = time.monotonic()
            try:
                pace.wait()
                outcome = "served"
            except QueueFull:
                outcome = "refused"
            results.append((outcome, time.monotonic() - started))

        threads = [threading.Thread(target=call) for _ in range(60)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)

        outcomes = [outcome for outcome, _ in results]
        self.assertEqual(len(results), 60)
        self.assertGreaterEqual(outcomes.count("served"), 1)
        self.assertLessEqual(outcomes.count("served"), 8)
        self.assertGreaterEqual(outcomes.count("refused"), 50)
        self.assertLess(max(elapsed for _, elapsed in results), 0.1 + 0.15)


class TestScryfallPace(TestCase):
    """The calls to Scryfall keep its 10 per second"""

    @patch(SCRYFALL_GET)
    def test_two_calls_in_a_row_are_a_tenth_of_a_second_apart(self, mock_get):
        """The printing in English and in Portuguese, one right after the
        other, leave Scryfall at least 0.1 s apart"""
        sent = []

        def answer(*_, **__):
            sent.append(time.monotonic())
            return _response(404)

        mock_get.side_effect = answer

        ScryfallClient().get_printing("M10", "146")
        ScryfallClient().get_printing("M10", "146", "pt")

        self.assertGreaterEqual(sent[1] - sent[0], 0.095)
