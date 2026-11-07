"""
@module: offensive names

Finds an offensive term in a public name (player, organizer, store, tournament, decklist,
account), the way a person would disguise it: accents, digits for letters, repeated letters,
loose letters, invisible characters and a term stuck to another word.
"""

import itertools
import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

from application.domain.moderation.offensive_terms import (
    CATEGORIES,
    CONTAINED_TERMS,
    NUMERIC_CODES,
    NUMERIC_PHRASES,
)

# The digits and symbols that stand for one letter in a disguised name.
LOOK_ALIKES = str.maketrans("03457@$", "oeastas")

# The ones that can be more than one letter, or nothing: "Hit1er" is an l, "H1tler" an i, "H!tler"
# and "H|tler" an i, and "Fala!" is a word and a mark. Every reading is tried; " " is the
# character as a separator.
AMBIGUOUS = {"1": ("i", "l"), "!": (" ", "i", "l"), "|": (" ", "l", "i")}

# Readings tried per name: past this many ambiguous characters the rest keep their first reading.
MAX_AMBIGUOUS = 6

# How many loose letters in a row are read as one word ("h i t l e r").
MIN_LOOSE_RUN = 3

NOT_A_LETTER = re.compile(r"[^a-z]+")
NOT_ALPHANUMERIC = re.compile(r"[^a-z0-9]+")
REPEATED_LETTER = re.compile(r"(.)\1+")


@dataclass(frozen=True)
class Offense:
    """The term found in a name and the category it belongs to."""

    category: str
    term: str


def _strip_invisible(text: str) -> str:
    """The text without the characters that print as nothing or bend the text (category Cf).

    Zero width spaces, the soft hyphen, the bidi marks and overrides, the word joiner, the byte
    order mark and the tags: they sit between the letters of a term and hide it.

    Args:
        text (str): the name as it was typed
    Returns:
        str: the same text without them
    """
    return "".join(char for char in text if unicodedata.category(char) != "Cf")


def _fold(text: str) -> str:
    """Lowercase, without accent: the NFKD also turns full-width letters into plain ones."""
    decomposed = unicodedata.normalize("NFKD", _strip_invisible(text).casefold())

    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _squeeze(word: str) -> str:
    """A word with every run of the same letter reduced to one letter."""
    return REPEATED_LETTER.sub(r"\1", word)


def _readings(folded: str) -> list[str]:
    """The folded name with the digits and symbols turned into letters, in every reading.

    Args:
        folded (str): the name folded with `_fold`
    Returns:
        list[str]: one text per way of reading the ambiguous characters (`AMBIGUOUS`)
    """
    spots = [at for at, char in enumerate(folded) if char in AMBIGUOUS][:MAX_AMBIGUOUS]
    readings = []

    for choice in itertools.product(*(AMBIGUOUS[folded[at]] for at in spots)):
        text = list(folded)

        for at, letter in zip(spots, choice):
            text[at] = letter

        # The characters past the limit keep their first reading.
        readings.append(
            "".join(AMBIGUOUS[char][0] if char in AMBIGUOUS else char for char in text).translate(
                LOOK_ALIKES
            )
        )

    return readings


def _words(reading: str) -> list[str]:
    """The words of a name read with its digits already turned into letters.

    A run of single letters ("h i t l e r", "h.i.t.l.e.r", "h_i_t_l_e_r") is joined in one word.

    Args:
        reading (str): one text of `_readings`
    Returns:
        list[str]: the words, only letters
    """
    words: list[str] = []
    loose: list[str] = []

    for word in [*NOT_A_LETTER.split(reading), ""]:
        if len(word) == 1:
            loose.append(word)
            continue

        words.extend(["".join(loose)] if len(loose) >= MIN_LOOSE_RUN else loose)
        loose = []

        if word:
            words.append(word)

    return words


def _build_terms() -> tuple[dict[str, tuple[str, str, int]], list[tuple[re.Pattern, str, str]]]:
    """Prepare the lists once.

    Returns:
        tuple: the whole-word terms (squeezed -> category, term, length as written) and the terms
            that count inside a word (pattern, category, term). The pattern lets each letter of
            the term repeat ("h+i+t+l+e+r+") and nothing else: "niger" is not in "nigger".
    """
    whole: dict[str, tuple[str, str, int]] = {}

    for category, terms in CATEGORIES.items():
        for term in terms:
            whole.setdefault(_squeeze(term), (category, term, len(term)))

    contained = [
        (re.compile("".join(f"{re.escape(letter)}+" for letter in term)), category, term)
        for term, category in CONTAINED_TERMS.items()
    ]

    return whole, contained


WHOLE_TERMS, CONTAINED = _build_terms()
SYMBOLS = [
    (category, term)
    for category, terms in CATEGORIES.items()
    for term in terms
    if not term.isascii()
]


def find_offense(name: str) -> Optional[Offense]:
    """The first offensive term in a name, or None when it is clean.

    A term is a whole word of the name; a short list of terms (`CONTAINED_TERMS`) counts inside
    a word too. A whole word is compared without its repeated letters, but it still has to be as
    long as the term was written, so "Niger" (the country) is not "nigger"; a term inside a word
    may only repeat its own letters, so "Hannigan" and "Nigeria" are not "nigga".

    shortcut: only the Latin alphabet is read, a look-alike from another one (Cyrillic "а")
    gets by; upgrade to a confusables table if it shows up.

    Args:
        name (str): the name as it was typed
    Returns:
        Optional[Offense]: the category and the term, None when nothing was found
    """
    clean = _strip_invisible(name)
    folded = _fold(clean)

    # Symbols with no letter in them are searched in the text as it came.
    for category, term in SYMBOLS:
        if term in clean:
            return Offense(category, term)

    tokens = NOT_ALPHANUMERIC.split(folded)

    for code in tokens:
        if code in NUMERIC_CODES:
            return Offense(NUMERIC_CODES[code], code)

    spoken = " ".join(["", *tokens, ""])

    for phrase, category in NUMERIC_PHRASES.items():
        if f" {phrase} " in spoken:
            return Offense(category, phrase)

    for reading in _readings(folded):
        offense = _scan(_words(reading))

        if offense:
            return offense

    return None


def _scan(words: list[str]) -> Optional[Offense]:
    """The first term found in the words of one reading of a name.

    Args:
        words (list[str]): the words, only letters
    Returns:
        Optional[Offense]: the category and the term, None when nothing was found
    """
    for word in words:
        for pattern, category, term in CONTAINED:
            if pattern.search(word):
                return Offense(category, term)

    squeezed = [_squeeze(word) for word in words]
    # Terms of more than one word are looked for in the words joined by a space.
    joined = " ".join(squeezed)
    sentence = f" {joined} "

    for squeezed_term, (category, term, length) in WHOLE_TERMS.items():
        if f" {squeezed_term} " in sentence and _long_enough(term, length, words, squeezed):
            return Offense(category, term)

    return None


def _long_enough(term: str, length: int, words: list[str], squeezed: list[str]) -> bool:
    """Whether the match of a one-word term was typed with as many letters as the term has.

    Args:
        term (str): the term as written in the list
        length (int): its length
        words (list[str]): the words of the name
        squeezed (list[str]): the same words without repeated letters
    Returns:
        bool: True for a term of more than one word, or when the matching word is long enough
    """
    if " " in term:
        return True

    target = _squeeze(term)

    return any(
        short == target and len(word) >= length for word, short in zip(words, squeezed)
    )
