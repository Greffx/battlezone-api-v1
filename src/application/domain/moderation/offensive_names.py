"""
@module: offensive names

Finds an offensive term in a public name (player, organizer, store, tournament, decklist,
account), the way a person would disguise it: accents, digits for letters, repeated letters,
loose letters and a term stuck to another word.
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

from application.domain.moderation.offensive_terms import (
    CATEGORIES,
    CONTAINED_TERMS,
    NUMERIC_CODES,
)

# The digits and symbols that stand for a letter in a disguised name.
LOOK_ALIKES = str.maketrans("013457@$", "oieastas")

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


def _fold(text: str) -> str:
    """Lowercase, without accent: the NFKD also turns full-width letters into plain ones."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())

    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _squeeze(word: str) -> str:
    """A word with every run of the same letter reduced to one letter."""
    return REPEATED_LETTER.sub(r"\1", word)


def _words(folded: str) -> list[str]:
    """The words of a folded name, digits already turned into letters.

    A run of single letters ("h i t l e r", "h.i.t.l.e.r", "h_i_t_l_e_r") is joined in one word.

    Args:
        folded (str): the name folded with `_fold`
    Returns:
        list[str]: the words, only letters
    """
    words: list[str] = []
    loose: list[str] = []

    for word in [*NOT_A_LETTER.split(folded.translate(LOOK_ALIKES)), ""]:
        if len(word) == 1:
            loose.append(word)
            continue

        words.extend(["".join(loose)] if len(loose) >= MIN_LOOSE_RUN else loose)
        loose = []

        if word:
            words.append(word)

    return words


def _build_terms() -> tuple[dict[str, tuple[str, str, int]], list[tuple[str, str, str]]]:
    """Prepare the lists once: the squeezed form of each term, to compare with a squeezed word.

    Returns:
        tuple: the whole-word terms (squeezed -> category, term, length as written) and the
            terms that count inside a word (squeezed, category, term)
    """
    whole: dict[str, tuple[str, str, int]] = {}

    for category, terms in CATEGORIES.items():
        for term in terms:
            whole.setdefault(_squeeze(term), (category, term, len(term)))

    contained = [
        (_squeeze(term), category, term) for term, category in CONTAINED_TERMS.items()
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
    a word too. A word is compared without its repeated letters, but it still has to be as long
    as the term was written, so "Niger" (the country) is not "nigger".

    shortcut: only the Latin alphabet is read, a look-alike from another one (Cyrillic "а")
    gets by; upgrade to a confusables table if it shows up.

    Args:
        name (str): the name as it was typed
    Returns:
        Optional[Offense]: the category and the term, None when nothing was found
    """
    folded = _fold(name)

    # Symbols with no letter in them are searched in the text as it came.
    for category, term in SYMBOLS:
        if term in name:
            return Offense(category, term)

    for code in NOT_ALPHANUMERIC.split(folded):
        if code in NUMERIC_CODES:
            return Offense(NUMERIC_CODES[code], code)

    words = _words(folded)
    squeezed = [_squeeze(word) for word in words]

    for word, short in zip(words, squeezed):
        for squeezed_term, category, term in CONTAINED:
            if squeezed_term in short and len(word) >= len(term):
                return Offense(category, term)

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
