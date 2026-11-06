"""
@module: decklist import domain

Reads a list of cards pasted as text into the lines of a deck: a name, how
many copies and in which section. The one place that knows the formats; which
card each name is belongs to the card search, not to this.
"""

import json
import re
from typing import Any, Optional

from pydantic import BaseModel

from application.domain.enums.decklist_section import DecklistSection
from application.domain.models.card import fold
from application.domain.models.decklist import FORBIDDEN_CHARACTERS, DecklistCard

MAIN = DecklistSection.MAIN
EXTRA = DecklistSection.EXTRA
SIDE = DecklistSection.SIDE

# The copies a line may ask for, the same ceiling as a card of a decklist.
MIN_QTY = 1
MAX_QTY = 99

# Stable identifiers of the refusals of an import.
BAD_QUANTITY_REASON = "import_bad_quantity"
BAD_FORMAT_REASON = "import_bad_format"

# Section names as they appear in exports and as players write them, folded.
SECTION_NAMES = {
    "main": MAIN,
    "main deck": MAIN,
    "deck": MAIN,
    "extra": EXTRA,
    "extra deck": EXTRA,
    # The Digimon Card Game calls its EXTRA section the Digi-Egg Deck.
    "digi-egg": EXTRA,
    "digi-egg deck": EXTRA,
    "side": SIDE,
    "side deck": SIDE,
    "sideboard": SIDE,
}

_COMMENTS = ("#", "//")
# More digits than this, past the zeros in front, is no count of copies, and
# int() of a few thousand digits raises: refused as a count out of range.
MAX_QTY_DIGITS = 3
# A whole number of the JSON past MAX_QTY_DIGITS digits, read without int() of it.
_HUGE = object()
_APOSTROPHES = str.maketrans({chr(0x2019): "'", chr(0x2018): "'"})
# "4 Name", "4x Name", "4 x Name": the count, an optional x, then the name.
_COUNTED = re.compile(r"(\d+)\s*[xX]?\s+(\S.*)")
# The code of a One Piece card: the set (OP01, ST01, EB01, PRB01, or P for the
# promos) and the number in it. OPTCGSim writes it with the count and no
# space: "1xOP01-001".
_OPTCG_CODE = r"[A-Z]{1,3}[0-9]{0,2}-[0-9]{3}"
_COUNTED_CODE = re.compile(rf"([0-9]+)\s*[xX]\s*({_OPTCG_CODE})")
# A code alone, or a name before it ("Nami OP01-016").
_OPTCG_PRINTING = re.compile(rf"(?:(.+?)\s+)?({_OPTCG_CODE})")
# "Pokémon: 6", "Lands: 24": a category with its count and nothing after it,
# as Pokémon TCG Live and MTG Arena export them.
_CATEGORY = re.compile(r"([^\d\s][^:]*):\s*\d+")
# The printing at the end of an exported name: set code in capitals and the
# number (Pokémon TCG Live, "Pikachu SVI 63", "Mew PR-SV 12"), or the set in
# brackets and the number (MTG Arena, "Lightning Bolt (M10) 146").
_LIVE_PRINTING = re.compile(r"(.+?) ([A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*) ([A-Z]{0,4}\d+[a-z]?)")
_ARENA_PRINTING = re.compile(r"(.+?) \(([A-Za-z0-9]+)\) (\S+)")


class ImportFormatError(ValueError):
    """A list that cannot be read, and where.

    Args:
        message (str): what is wrong, in English
        reason (str): stable identifier of the rule broken
        line (Optional[int]): line, or item of a JSON list, it is on
    """

    def __init__(self, message: str, *, reason: str, line: Optional[int] = None):
        super().__init__(message)
        self.reason = reason
        self.line = line


class ImportLine(BaseModel):
    """One line of an import: a name to look up, its copies and its section.

    `line` is the line of the text it was read from, counted from 1; in a
    JSON list it is the position of the item, counted from 1 across sections.
    """

    line: int
    name: str
    qty: int
    section: DecklistSection


class DecklistImport(BaseModel):
    """What an import found: the cards of the deck, and the lines it could not match."""

    cards: list[DecklistCard] = []
    not_found: list[ImportLine] = []


class Printing(BaseModel):
    """The printing an exported line names: the card name, the official code
    of its edition, in capitals, and its number in that edition. For One Piece
    the code is the whole card code and there is no number."""

    name: str
    code: str
    number: str


def printing_of(name: str) -> Optional[Printing]:
    """The printing at the end of the name of an exported line.

    Args:
        name (str): name as the line wrote it
    Returns:
        Optional[Printing]: name, code and number; None when the name ends
            in no printing
    """
    printed = _LIVE_PRINTING.fullmatch(name) or _ARENA_PRINTING.fullmatch(name)

    if not printed:
        return None

    return Printing(name=printed[1], code=printed[2].upper(), number=printed[3])


def optcg_printing_of(name: str) -> Optional[Printing]:
    """The One Piece card code a line names, alone or after the card name.

    Args:
        name (str): name as the line wrote it
    Returns:
        Optional[Printing]: the code as `code` (the number is not apart, since
            the code is the whole id of the printing) and the name before it,
            empty when the line is the code alone; None when there is no code
    """
    coded = _OPTCG_PRINTING.fullmatch(name)

    return Printing(name=coded[1] or "", code=coded[2], number="") if coded else None


def without_printing(name: str) -> Optional[str]:
    """The name of an exported line without the printing at its end.

    Args:
        name (str): name as the line wrote it
    Returns:
        Optional[str]: the name before the set and number, None when the name
            ends in no printing
    """
    printing = printing_of(name)

    return printing.name if printing else None


def section_named(text: str) -> Optional[DecklistSection]:
    """The section a header or a JSON key names, ignoring case, accents and a colon.

    Args:
        text (str): header line or key
    Returns:
        Optional[DecklistSection]: the section, None when it names none
    """
    return SECTION_NAMES.get(" ".join(fold(text.strip().rstrip(":")).split()))


def parse_import(text: str) -> list[ImportLine]:
    """Read the lines of a pasted list, in the order they were written.

    Text that starts with `[` or `{` is read as JSON: a list of names, a list
    of objects `{name, qty?, section?}`, or an object of such lists by
    section. Anything else is read line by line.

    Args:
        text (str): the list as pasted
    Returns:
        list[ImportLine]: one per card line, comments and headers left out
    Raises:
        ImportFormatError: a copy count out of 1-99 (reason
            `import_bad_quantity`), or JSON that is not one of the shapes
            above (reason `import_bad_format`)
    """
    if text.lstrip().startswith(("[", "{")):
        try:
            data = json.loads(text, parse_int=_json_int)
        # A JSON nested a thousand levels deep is no list of cards either.
        except (ValueError, RecursionError) as exc:
            raise ImportFormatError(
                "The list looks like JSON but is not valid JSON.", reason=BAD_FORMAT_REASON
            ) from exc

        return _parse_json(data)

    return _parse_lines(text)


def _parse_lines(text: str) -> list[ImportLine]:
    """Read the text format: one card per line, under optional section headers."""
    lines = []
    section = MAIN

    for number, raw in enumerate(_split_lines(text), start=1):
        # In the text the tab is spacing, between the count and the name or
        # inside the name; every other forbidden character is refused.
        content = raw.replace("\t", " ")

        if FORBIDDEN_CHARACTERS.search(content):
            raise ImportFormatError(
                f"Line {number} has a control character.", reason=BAD_FORMAT_REASON, line=number
            )

        content = content.strip()

        if not content or content.startswith(_COMMENTS):
            continue

        category = _CATEGORY.fullmatch(content)
        header = section_named(category[1] if category else content)

        if header:
            section = header
            continue

        # A category of the export is not a section of the deck, nor a card.
        if category:
            continue

        counted = _COUNTED_CODE.fullmatch(content) or _COUNTED.fullmatch(content)
        qty, name = (_count(number, counted[1]), counted[2]) if counted else (1, content)
        lines.append(_line(number, name, qty, section))

    return lines


def _count(number: int, digits: str) -> int:
    """The copies a line asks for, by value ("0099" is 99). A value of more
    than MAX_QTY_DIGITS digits is refused here, without the number: int() of
    a few thousand digits raises, and any number said would be made up."""
    value = digits.lstrip("0") or "0"

    if len(value) > MAX_QTY_DIGITS:
        raise ImportFormatError(
            f"Line {number} asks for more than {MAX_QTY} copies; "
            f"a card takes {MIN_QTY} to {MAX_QTY}.",
            reason=BAD_QUANTITY_REASON,
            line=number,
        )

    return int(value)


def _json_int(digits: str) -> Any:
    """A whole number of the JSON; past MAX_QTY_DIGITS digits, the _HUGE
    marker, so a count of thousands of digits is refused as a count."""
    return int(digits) if len(digits.lstrip("-")) <= MAX_QTY_DIGITS else _HUGE


def _split_lines(text: str) -> list[str]:
    """The lines of the text, broken only at the line breaks a text editor
    writes (\n, \r\n, \r): any other control character stays in its line,
    where it is refused."""
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _parse_json(data: Any) -> list[ImportLine]:
    """Read the JSON shapes: a list of items, or an object of lists by section."""
    if isinstance(data, list):
        items = [(item, MAIN) for item in data]
    elif isinstance(data, dict):
        items = []

        for key, values in data.items():
            section = section_named(key)

            if not section or not isinstance(values, list):
                raise ImportFormatError(
                    f"{key!r} is not a section with a list of cards.", reason=BAD_FORMAT_REASON
                )

            items.extend((item, section) for item in values)
    else:
        raise ImportFormatError(
            "A JSON list must be a list of cards or an object of them by section.",
            reason=BAD_FORMAT_REASON,
        )

    return [
        _json_item(position, item, section) for position, (item, section) in enumerate(items, 1)
    ]


def _json_item(position: int, item: Any, section: DecklistSection) -> ImportLine:
    """One item of a JSON list: a name, or an object with a name.

    The section of the object, when it has one, wins over the one it is under.
    """
    if isinstance(item, str):
        return _line(position, item, 1, section)

    if not isinstance(item, dict) or not isinstance(item.get("name"), str):
        raise ImportFormatError(
            f"Item {position} has no card name.", reason=BAD_FORMAT_REASON, line=position
        )

    qty = item.get("qty", 1)

    if qty is _HUGE:
        raise ImportFormatError(
            f"Item {position} has a count of more than {MAX_QTY_DIGITS} digits; "
            f"a card takes {MIN_QTY} to {MAX_QTY}.",
            reason=BAD_QUANTITY_REASON,
            line=position,
        )

    # bool is an int to Python, and true is not a count.
    if isinstance(qty, bool) or not isinstance(qty, int):
        raise ImportFormatError(
            f"Item {position} has a count that is not a whole number.",
            reason=BAD_QUANTITY_REASON,
            line=position,
        )

    if "section" in item:
        named = section_named(item["section"]) if isinstance(item["section"], str) else None

        if not named:
            raise ImportFormatError(
                f"Item {position} names no known section.", reason=BAD_FORMAT_REASON, line=position
            )

        section = named

    return _line(position, item["name"], qty, section)


def _line(number: int, name: str, qty: int, section: DecklistSection) -> ImportLine:
    """A line with its name tidied and its count checked."""
    if not name.split():
        raise ImportFormatError(
            f"Item {number} has no card name.", reason=BAD_FORMAT_REASON, line=number
        )

    if FORBIDDEN_CHARACTERS.search(name.replace("\t", " ")):
        raise ImportFormatError(
            f"Item {number} has a control character.", reason=BAD_FORMAT_REASON, line=number
        )

    if not MIN_QTY <= qty <= MAX_QTY:
        raise ImportFormatError(
            f"Line {number} asks for {qty} copies; a card takes {MIN_QTY} to {MAX_QTY}.",
            reason=BAD_QUANTITY_REASON,
            line=number,
        )

    # The card APIs write the straight apostrophe; a phone types the curly one.
    tidy = " ".join(name.split()).translate(_APOSTROPHES)

    return ImportLine(line=number, name=tidy, qty=qty, section=section)
