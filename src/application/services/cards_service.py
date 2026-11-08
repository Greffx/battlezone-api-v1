"""
@module: cards service class
"""

import logging
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Optional

from application.domain.enums.card_game import CardGame
from application.domain.models.card import Card, fold, normalize_regulation_mark
from application.domain.models.deck_rules import DECK_RULES, SECTION_NOT_IN_GAME_REASON
from application.domain.models.decklist import DecklistCard
from application.domain.models.decklist_import import (
    BAD_QUANTITY_REASON,
    MAX_QTY,
    DecklistImport,
    ImportFormatError,
    ImportLine,
    Printing,
    optcg_printing_of,
    parse_import,
    printing_of,
)
from application.services.card_catalog_service import CATALOG_LANGUAGES
from application.services.card_printings_service import CardPrintingsService
from infrastructure.clients.card_results import API_ERRORS
from infrastructure.clients.card_clients import default_clients
from infrastructure.repositories.cards_repository import CardsRepository
from utils import datetime_utils
from utils.exceptions.common_exceptions import BadGatewayException, UnprocessableException

logger = logging.getLogger(__name__)

# How many cards the search answers.
SEARCH_LIMIT = 60
# shortcut: new cards of a set only show up once the term expires; switch to
# refreshing per set if that gets in the way.
SEARCH_FRESH_FOR = timedelta(days=30)

# The games printed in Portuguese whose API has the Portuguese names, searched
# in both languages and joined, Portuguese first: a card with no Portuguese
# printing ("Lightning Phoenix") still shows up for "lightning". The others are
# searched in English.
LANGUAGES = {
    CardGame.POKEMON: ("pt", "en"),
    CardGame.MAGIC: ("pt", "en"),
    CardGame.YUGIOH: ("pt", "en"),
}
ENGLISH_ONLY = ("en",)

# The games whose API ignores accents in a name search ("relampago" finds
# "Relâmpago"; checked on each in BP-61), so a term is remembered without them.
# Riftcodex matches approximately and answers other cards for "jínx" than for
# "jinx", and TCGdex takes "pokémon" and "pokemon" for different names: those
# keep the accents in the term.
ACCENT_BLIND = {
    CardGame.MAGIC,
    CardGame.YUGIOH,
    CardGame.LORCANA,
    CardGame.ONE_PIECE,
    CardGame.DIGIMON,
}

# The games whose API matches a name that contains the term and answers all of
# them, or says when it cut them: a term that holds a shorter one already
# searched in full is answered from the database. Riftcodex is out: its search
# is approximate and answers 10 cards at most.
CONTAINS_SEARCH = {
    CardGame.MAGIC,
    CardGame.YUGIOH,
    CardGame.LORCANA,
    CardGame.ONE_PIECE,
    CardGame.POKEMON,
    CardGame.DIGIMON,
}

# The games whose search shows one line for each name, the card kept being the one with a picture
# and then the lowest id: Magic, whose catalog is one card for each name but whose table also
# holds the prints that searches and imports stored, and Lorcana, whose API answered one card for
# each name and version. The import does not use it: it chooses among every print.
ONE_PER_NAME = {CardGame.MAGIC, CardGame.LORCANA}
# A catalog this old is still the last truth we have, but is worth a warning.
CATALOG_WARN_AFTER = timedelta(days=30)

# shortcut: sanity ceilings on one import, far above any deck: the text in
# UTF-8 bytes, and what it may look up, one search per distinct name and
# section; raise them if real lists come near.
MAX_IMPORT_BYTES = 20 * 1024
IMPORT_TEXT_TOO_LONG_REASON = "import_text_too_long"
MAX_IMPORT_ENTRIES = 200
IMPORT_TOO_MANY_CARDS_REASON = "import_too_many_cards"
IMPORT_OVER_LIMIT_REASON = "import_over_limit"
# The Leader of One Piece is set apart from the 50 of its Main, and a deck has one.
LEADER_TYPE = "Leader"
LEADER_SECTION = "leader"
LEADER_LIMIT = 1
# The term column of the cache holds 60 characters; a longer name is searched
# by its first 60, which still finds it, since the search is by "contains".
MAX_TERM_LENGTH = 60

# The fewest characters a search takes, as the search route asks: an imported
# name shorter than this is no card name, and is not searched at all.
MIN_TERM_LENGTH = 3

# The languages of a term are asked of the API at once: two at most.
API_WORKERS = 2


def same_card(game: CardGame, card: Card) -> str:
    """What makes two cards of different languages the same card.

    TCGdex and YGOPRODeck keep the id across languages. Scryfall gives each
    printing an id of its own, so Magic goes by the English name, which is what
    its oracle_id stands for: one oracle card per name. The cache stores the
    English name (`name_en`) and not the oracle_id, so this works for the
    cards read back from the database as well.

    Args:
        game (CardGame): game of the card
        card (Card): card of either language
    Returns:
        str: key equal for the same card in both languages
    """
    if game == CardGame.MAGIC:
        return card.oracle_key()

    return card.api_id


def normalize_term(query: str) -> str:
    """The same search however it was typed: lower case, no spaces at the ends.

    Args:
        query (str): term as the player typed it
    Returns:
        str: term as it is remembered
    """
    # Cut after lower(): "İ" lowers to two characters, and the column holds 60.
    return query.strip().lower()[:MAX_TERM_LENGTH]


def is_plain_term(key: str) -> bool:
    """Whether a term is only letters, digits, spaces and apostrophes.

    Any other character may be syntax to an API (Lorcast reads a loose "-" as a
    negation), and a search that was read as another one is not "every card whose
    name contains the term".

    Args:
        key (str): the term as it is remembered
    Returns:
        bool: True when nothing in it can be taken for syntax
    """
    return all(char.isalnum() or char in " '" for char in key)


def _import_preference(card: Card) -> tuple:
    """What an import prefers among the prints of a name, smallest first: the newest
    regulation mark (a card with none last), then one with a picture, then the newest
    edition (one with no date last). Ties keep the order of the search (min returns the
    first)."""
    mark = normalize_regulation_mark(card.regulation_mark)

    return (
        -ord(mark) if mark else 1,
        not card.image_url,
        -card.released_on.toordinal() if card.released_on else 1,
    )


def search_key(game: CardGame, term: str) -> str:
    """How a term is remembered: without accents where the API of the game
    ignores them, so "relâmpago" and "relampago" are one search.

    Args:
        game (CardGame): game of the search
        term (str): normalized term, which is also what the API is asked
    Returns:
        str: the term in `card_search`
    """
    return fold(term) if game in ACCENT_BLIND else term


class CardsService:
    """Cards service class

    The deck builder searches through here and not straight on the APIs of
    the games: the cards it finds are kept, and the API of a game is only
    called for a term that was not searched in the last 30 days. The term is
    remembered and not only the cards, because holding "Dark Magician" does
    not mean holding every card named "Dark". A term holding a shorter one
    that the API answered in full is not asked either, and a language of a
    game with its whole catalog stored is never asked.
    """

    def __init__(
        self,
        repo: Optional[CardsRepository] = None,
        clients: Optional[dict] = None,
        printings: Optional[CardPrintingsService] = None,
    ):
        self._repo = repo or CardsRepository()
        self._printings = printings
        self._clients = clients or default_clients()

    def search(self, game: CardGame, query: str, offset: int = 0) -> list[Card]:
        """Search the cards of a game by name

        In Portuguese and in English where the game has Portuguese, joined
        with the Portuguese card kept where the same card is in both; each
        language is remembered on its own, and one failing leaves the other.
        Whatever the source, the API or the database, the answer follows one
        rule: only cards whose name or English name contains the term, the
        ones that start with it first, then by English name; cut at 60 last.

        The database alone answers the languages of a game whose catalog is stored
        (all its `CATALOG_LANGUAGES`), a term searched in the last 30 days, and a term
        that holds a shorter one the API answered in full in the last 30 days (see
        `CONTAINS_SEARCH`); the API answers the rest. A language outside the catalog
        (Magic in Portuguese) takes the second way, whatever the catalog, and is joined
        with the catalog's, Portuguese first.

        The answer is a page of 60 of that list, from `offset` on ("show more" asks
        for 60, 120...). With the catalog, each language is read up to `offset + 60`
        and the slice is cut after the join. For the other games the first page goes
        to the API as ever, and the next ones answer from the database, with what the
        term stored: where the API cut its answer (Scryfall pages at 175, the
        Portuguese list of TCGdex stops at 60) "show more" shows only what came, and
        the order of a page 0 straight from the API can differ a little from the order
        of the database, which also holds the cards of other searches.

        Args:
            game (CardGame): game of the tournament
            query (str): term as the player typed it
            offset (int): cards of the answer to skip, a multiple of 60 in practice
        Returns:
            list[Card]: up to 60 cards
        Raises:
            BadGatewayException: 502 `card_api_unavailable` when the API of the
                game failed in a language, for a term never searched in it, and
                the other languages found nothing
        """
        term = normalize_term(query)
        key = search_key(game, term)
        langs = LANGUAGES.get(game, ENGLISH_ONLY)
        moment = datetime_utils.now()

        # On the catalog the first offset + 60 of each of its languages are all that can reach
        # the page asked for (the rows of a card in two languages share its rank in the
        # list they come from). The languages from the API are not cut before the join:
        # Magic joins by English name, so one card is many rows. Where the game shows one
        # line a name, the query keeps one row for each name before it cuts.
        catalog = self._catalog_langs(game, langs, moment)
        limit = offset + SEARCH_LIMIT
        one_per_name = game in ONE_PER_NAME
        searched, stored = {}, set(catalog)

        if offset:
            # A next page never calls the API: the first one stored what it answered.
            stored |= set(langs)
        else:
            others = [lang for lang in langs if lang not in catalog]
            searched = {lang: self._repo.get_searched_at(game, key, lang) for lang in others}
            fresh = {
                lang
                for lang, searched_at in searched.items()
                if searched_at and moment - searched_at < SEARCH_FRESH_FOR
            }
            stored |= fresh | {
                lang
                for lang in others
                if lang not in fresh and self._held_by_shorter_term(game, key, lang, moment)
            }

        asked = self._ask_apis(game, term, [lang for lang in langs if lang not in stored])
        answers = []
        failure = None

        # The database is read and written here, in the thread of the caller:
        # only the HTTP calls of the clients ran in the pool.
        for lang in langs:
            try:
                if lang in stored:
                    answers.append(
                        self._repo.list_by_name(
                            game,
                            term,
                            lang,
                            limit=limit if lang in catalog else None,
                            one_per_name=one_per_name,
                        )
                    )
                else:
                    answers.append(
                        self._settle(
                            game,
                            key,
                            lang,
                            asked=asked[lang],
                            searched_at=searched[lang],
                            moment=moment,
                            one_per_name=one_per_name,
                            reread=bool(catalog),
                        )
                    )
            except BadGatewayException as exc:
                failure = exc

        joined = {}

        # Portuguese comes first, so it is the one kept for a card in both.
        for card in (card for answer in answers for card in answer):
            joined.setdefault(same_card(game, card), card)

        # An API can match more than the name (Scryfall reads the card text):
        # the cache could never give those back, so neither does the API.
        folded = fold(term)
        found = sorted(
            (card for card in joined.values() if card.matches(folded)),
            key=lambda card: card.rank(folded),
        )

        # Nothing found while a language was down is not "no card": the card
        # may be in the language that failed.
        if failure and not found:
            raise failure

        return found[offset : offset + SEARCH_LIMIT]

    def _catalog_langs(self, game: CardGame, langs: tuple, moment: datetime) -> set[str]:
        """The languages of the search the database answers whole, from the catalog

        The catalog counts only when it is complete in every one of the languages the
        game has one in (`CATALOG_LANGUAGES`): a game with Portuguese and English
        halfway is searched on the API as before. Of the languages of the search,
        those outside the catalog are not in the answer (Magic in Portuguese).

        A catalog past 30 days still answers, as the last truth there is, and
        is logged as a warning: the job is not running.

        Args:
            game (CardGame): game of the search
            langs (tuple): languages the game is searched in
            moment (datetime): now
        Returns:
            set[str]: the languages answered from the database, none without a complete
                catalog
        """
        synced = self._repo.get_catalog(game)
        wanted = CATALOG_LANGUAGES[game]

        if not all(lang in synced for lang in wanted):
            return set()

        oldest = min(synced[lang] for lang in wanted)

        if moment - oldest > CATALOG_WARN_AFTER:
            logger.warning("The %s catalog was last synchronized on %s.", game, oldest)

        return {lang for lang in langs if lang in wanted}

    def _held_by_shorter_term(
        self, game: CardGame, key: str, lang: str, moment: datetime
    ) -> bool:
        """Whether a shorter term inside this one was searched in full, lately

        Every card whose name contains the term contains that shorter term
        too, so the cards of the term are all stored already. Only for a game
        whose API matches a name that contains the term.

        Args:
            game (CardGame): game of the search
            key (str): the term as it is remembered
            lang (str): language of the search
            moment (datetime): now
        Returns:
            bool: True when the database can answer the term
        """
        return game in CONTAINS_SEARCH and self._repo.has_complete_search_contained(
            game, key, lang, since=moment - SEARCH_FRESH_FOR
        )

    def _ask_apis(self, game: CardGame, term: str, langs: list[str]) -> dict[str, Future]:
        """Ask the API of the game for the term in these languages, all at once

        Only the HTTP calls go to the pool, never the database: a psycopg2
        connection is not to be shared between threads. The pace of
        YGOPRODeck holds across the threads, under its own lock.

        Args:
            game (CardGame): game of the search
            term (str): normalized term
            langs (list[str]): languages the stored answer is missing or old in
        Returns:
            dict[str, Future]: the call of each language, done; its result
                raises what the client raised
        """
        client = self._clients[game]

        def ask(lang: str) -> list[Card]:
            return client.search(term) if lang == "en" else client.search(term, lang=lang)

        with ThreadPoolExecutor(max_workers=API_WORKERS) as pool:
            return {lang: pool.submit(ask, lang) for lang in langs}

    def _settle(
        self,
        game: CardGame,
        key: str,
        lang: str,
        *,
        asked: Future,
        searched_at: Optional[datetime],
        moment: datetime,
        one_per_name: bool = False,
        reread: bool = False,
    ) -> list[Card]:
        """The answer of one language from its API call: stored when it came,
        the old stored answer when the API failed

        Args:
            game (CardGame): game of the search
            key (str): the term as it is remembered
            lang (str): language of the call
            asked (Future): the finished call to the API
            searched_at (Optional[datetime]): when the term was last searched
                in this language, None if never
            moment (datetime): now, the time the answer is stored with
            one_per_name (bool): whether the stored answer, read when the API failed, keeps
                one card for each name
            reread (bool): whether the answer, once stored, is the list the database gives
                for the term and not the raw answer of the API: for a game with a catalog,
                so the first search of a term answers what the second one will (the
                database also holds the cards other searches stored)
        Returns:
            list[Card]: every card of that language, cut only after the join
        Raises:
            BadGatewayException: 502 `card_api_unavailable` when the API failed
                and the term was never searched in this language
        """
        try:
            cards = asked.result()
        except API_ERRORS as exc:
            logger.error("The card API of %s failed for %r (%s): %s", game, key, lang, exc)

            # An old answer beats no answer: the term was searched before, so
            # what is stored is what the API said then.
            if searched_at:
                return self._repo.list_by_name(game, key, lang, one_per_name=one_per_name)

            raise BadGatewayException(
                "The card search of this game is unavailable. Try again later.",
                reason="card_api_unavailable",
            ) from exc

        logger.info("Storing %d %s cards for the term %r (%s).", len(cards), game, key, lang)
        complete = getattr(cards, "complete", False) and is_plain_term(key)
        self._repo.save_search(game, key, lang, cards, searched_at=moment, complete=complete)

        if reread:
            return self._repo.list_by_name(game, key, lang, one_per_name=one_per_name)

        return cards

    def import_list(self, game: CardGame, text: str) -> DecklistImport:
        """Turn a pasted list into the cards of a deck, without saving anything

        Each distinct name is looked up once, one after the other, by the
        search of the deck builder (the cache first, the API for a new term):
        the API of Yu-Gi-Oh! blocks past 20 calls a second. A line takes the
        first card of the search whose name or English name is equal to it,
        ignoring case and accents. A name that ends in the printing of an
        export (Pokémon TCG Live "SVI 63", MTG Arena "(M10) 146") takes that
        printing, by its edition and number (see CardPrintingsService); with
        none of that name, the name without the printing is searched, and the
        name as written only when that finds no card of the name either. A
        line still with none goes to `not_found`, and no look-alike is taken
        in its place. The same card twice in a section is one card with the
        copies added.

        Args:
            game (CardGame): game of the deck
            text (str): the list as pasted
        Returns:
            DecklistImport: the cards found, in the order of the list, and the
                lines not found
        Raises:
            UnprocessableException: a text past 20 KB (reason
                `import_text_too_long`, details `limit`); a JSON that is not a
                list of cards (reason `import_bad_format`, details `line` when
                an item is at fault); a count out of 1-99, also once added up
                (reason `import_bad_quantity`, details `line`); a section the
                game has not (reason `section_not_in_game`, details `line` of
                the first such card and `sections`); more than 200 distinct
                entries (reason `import_too_many_cards`, details `limit`); more
                copies found in a section than the game takes, or more than one
                Leader (reason `import_over_limit`, details `section`, `limit`
                and `count` of the first, and `over` with every one)
            BadGatewayException: 502 `card_api_unavailable` when the API of the
                game failed for a name never searched
        """
        # surrogatepass: a lone surrogate is refused by the parser, with its line.
        if len(text.encode("utf-8", "surrogatepass")) > MAX_IMPORT_BYTES:
            raise UnprocessableException(
                f"An import takes at most {MAX_IMPORT_BYTES} bytes of text.",
                reason=IMPORT_TEXT_TOO_LONG_REASON,
                details={"limit": MAX_IMPORT_BYTES},
            )

        try:
            lines = parse_import(text)
        except ImportFormatError as exc:
            raise UnprocessableException(
                str(exc),
                reason=exc.reason,
                details=None if exc.line is None else {"line": exc.line},
            ) from exc

        self._require_import_sections(game, lines)

        if len({(fold(line.name), line.section) for line in lines}) > MAX_IMPORT_ENTRIES:
            raise UnprocessableException(
                f"An import takes at most {MAX_IMPORT_ENTRIES} distinct cards.",
                reason=IMPORT_TOO_MANY_CARDS_REASON,
                details={"limit": MAX_IMPORT_ENTRIES},
            )

        found: dict[str, Optional[Card]] = {}
        result = DecklistImport()
        positions: dict[tuple, int] = {}

        printed: dict[tuple, Optional[Card]] = {}
        leaders: set[str] = set()

        for line in lines:
            printing = (
                optcg_printing_of(line.name)
                if game == CardGame.ONE_PIECE
                else printing_of(line.name)
            )
            card = self._find_printed(game, printing, printed) if printing else None

            # A line that ends in a printing is an export: the name before the
            # printing is the card nearly always, so it is looked up next, and
            # the whole name only if it finds no card of that name.
            if not card and printing:
                card = self._find_named(game, printing.name, found)

            # A One Piece line with a code is a code, never a card name: the
            # name search would ask three lists for it and find nothing.
            if not card and not (game == CardGame.ONE_PIECE and printing):
                card = self._find_named(game, line.name, found)

            if not card:
                result.not_found.append(line)
                continue

            if game == CardGame.ONE_PIECE and card.type == LEADER_TYPE:
                leaders.add(card.api_id)

            self._add(game, result.cards, positions, card, line)

        self._require_within_limits(game, result.cards, leaders)

        return result

    @staticmethod
    def _require_within_limits(
        game: CardGame, cards: list[DecklistCard], leaders: set[str]
    ) -> None:
        """Refuse an import with more copies in a section than the game takes.

        Every section over is reported, not only the first. The Leader of One
        Piece does not count in its Main and has a limit of its own.

        Args:
            game (CardGame): game of the deck
            cards (list[DecklistCard]): the cards found; what went to not_found
                is not in it, so it does not count
            leaders (set[str]): ids of the found cards that are a Leader
        Raises:
            UnprocessableException: reason `import_over_limit`, details
                `section`, `limit` and `count` of the first section over, and
                `over` with all of them (`section`, `limit`, `count`); the
                Leaders are the section `leader`
        """
        rules = DECK_RULES[game]
        over = []

        for section in rules.sections:
            limit = rules.maximum(section)
            count = sum(
                card.qty
                for card in cards
                if card.section == section and card.api_id not in leaders
            )

            if limit is not None and count > limit:
                over.append({"section": section.value, "limit": limit, "count": count})

        leader_count = sum(card.qty for card in cards if card.api_id in leaders)

        if leader_count > LEADER_LIMIT:
            over.append({"section": LEADER_SECTION, "limit": LEADER_LIMIT, "count": leader_count})

        if over:
            first, *others = over
            message = (
                f"The list has {first["count"]} cards in {first["section"]}; "
                f"a {game.value} deck takes at most {first["limit"]}."
            )

            for other in others:
                message += (
                    f" It also has {other["count"]} cards in {other["section"]} "
                    f"(at most {other["limit"]})."
                )

            raise UnprocessableException(
                message,
                reason=IMPORT_OVER_LIMIT_REASON,
                details={**first, "over": over},
            )

    @staticmethod
    def _require_import_sections(game: CardGame, lines: list[ImportLine]) -> None:
        """Refuse an import with a line in a section the game has not.

        Args:
            game (CardGame): game of the deck
            lines (list[ImportLine]): lines read
        Raises:
            UnprocessableException: reason `section_not_in_game`, details
                `line` of the first such line and `sections` it names
        """
        rules = DECK_RULES[game]
        foreign = [line for line in lines if not rules.allows(line.section)]

        if foreign:
            sections = sorted({line.section.value for line in foreign})
            names = ", ".join(sections)
            raise UnprocessableException(
                f"A {game.value} deck has no {names} section "
                f"(line {foreign[0].line}).",
                reason=SECTION_NOT_IN_GAME_REASON,
                details={"line": foreign[0].line, "sections": sections},
            )

    def _find_printed(
        self, game: CardGame, printing: Printing, printed: dict[tuple, Optional[Card]]
    ) -> Optional[Card]:
        """The exact printing a line names by its edition and number.

        Args:
            game (CardGame): game of the deck
            printing (Printing): name, code and number of the line
            printed (dict[tuple, Optional[Card]]): what each printing already
                found in this import, so a printing is looked up once
        Returns:
            Optional[Card]: the printing, named as the line names it
        """
        key = (printing.code, printing.number, fold(printing.name))

        if key not in printed:
            printed[key] = self._printings_service().find(game, printing)

        return printed[key]

    def _printings_service(self) -> CardPrintingsService:
        """The printings service, opened on the first line with a printing:
        it holds a connection of its own."""
        if self._printings is None:
            self._printings = CardPrintingsService(self._repo)

        return self._printings

    def _find_named(
        self, game: CardGame, name: str, found: dict[str, Optional[Card]]
    ) -> Optional[Card]:
        """The card of the search named exactly this, None when there is none.

        Of the cards with that name: the one with the newest regulation mark, which is
        the one that plays in the Standard in force (a card with no mark last), even with
        no picture (the screen shows its name); then one with a picture before one
        without; then the one whose edition came out last, an edition with no date after
        the dated ones; then the first, in the order of the search. The print of 1999 is
        rarely the one a player means.

        With a catalog, the prints are read from the database without the cut: the search
        shows one line for some games and cuts at 60 for all, and the newest prints of a name
        with more than 60 of them (Pikachu) come after the cut. The database is read first, and
        the API only when a language of the game is outside the catalog and the name is not
        found there (Magic, whose Portuguese names come from the API): the search then runs,
        which stores what the API answered, and the database is read again. A Magic name in
        English that the catalog has never reaches the API, so the card is the English print, or
        the Portuguese one if an earlier search stored it. Without a catalog, the search.

        shortcut: the print the player meant (a legal reprint, a card of another mark) is
        not weighed, only the newest mark; weigh the printing by the format of the
        tournament when a list asks for it.

        Args:
            game (CardGame): game of the deck
            name (str): name to look up
            found (dict[str, Optional[Card]]): what each folded name already
                found in this import, so a name is searched once
        Returns:
            Optional[Card]: the card, in the order of the search
        """
        key = fold(name)

        if len(name.strip()) < MIN_TERM_LENGTH:
            return None

        if key not in found:
            langs = LANGUAGES.get(game, ENGLISH_ONLY)
            catalog = self._catalog_langs(game, langs, datetime_utils.now())
            named = self._all_named(game, name) if catalog else []

            # A language outside the catalog (all of them without one) comes from the API.
            if not named and not set(langs) <= catalog:
                results = self.search(game, name)
                named = (
                    self._all_named(game, name)
                    if catalog
                    else [card for card in results if card.is_named(name)]
                )

            found[key] = min(named, key=_import_preference, default=None)

        return found[key]

    def _all_named(self, game: CardGame, name: str) -> list[Card]:
        """Every card of the database named exactly this, with no cut, the Portuguese row
        first where a card is stored in both languages.

        Args:
            game (CardGame): game of the deck
            name (str): name to look up
        Returns:
            list[Card]: the cards, in the order of the query of each language
        """
        joined = {}

        for lang in LANGUAGES.get(game, ENGLISH_ONLY):
            for card in self._repo.list_named(game, name, lang):
                joined.setdefault(same_card(game, card), card)

        return [card for card in joined.values() if card.is_named(name)]

    @staticmethod
    def _add(
        game: CardGame,
        cards: list[DecklistCard],
        positions: dict[tuple, int],
        card: Card,
        line: ImportLine,
    ) -> None:
        """Put a found line in the deck, adding to the same card of the same section: for
        Magic the same card is the same English name, so a line in English and one in Portuguese
        for a card are one line of the deck, with the id, name and picture of the first.

        Args:
            game (CardGame): game of the deck
            cards (list[DecklistCard]): deck being built, in the order of the list
            positions (dict[tuple, int]): where each (card, section) already is
            card (Card): card the line found
            line (ImportLine): the line
        Raises:
            UnprocessableException: the copies added pass 99 (reason
                `import_bad_quantity`, details `line`)
        """
        key = (same_card(game, card), line.section)

        if key not in positions:
            positions[key] = len(cards)
            cards.append(
                DecklistCard(
                    api_id=card.api_id,
                    name=card.name,
                    image_url=card.image_url,
                    section=line.section,
                    qty=line.qty,
                    oracle_name=card.oracle_name,
                )
            )
            return

        existing = cards[positions[key]]
        total = existing.qty + line.qty

        if total > MAX_QTY:
            raise UnprocessableException(
                f"Line {line.line} takes {card.name} to {total} copies; "
                f"a card takes at most {MAX_QTY}.",
                reason=BAD_QUANTITY_REASON,
                details={"line": line.line},
            )

        cards[positions[key]] = existing.model_copy(update={"qty": total})
