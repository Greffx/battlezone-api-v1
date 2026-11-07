"""
@module: offensive names

Finds an offensive term in a public name (player, organizer, store, tournament, decklist,
account), the way a person would disguise it: accents, digits for letters, repeated letters,
loose letters, invisible characters and a term stuck to another word.

The text is not rewritten into readings: `1`, `!` and `|` stay in it, and the pattern of each term
lets an `i` or an `l` be any of them. There is no cap to hide behind.
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

from application.domain.moderation.invisible_characters import FILLER_CODE_POINTS
from application.domain.moderation.offensive_terms import (
    CATEGORIES,
    CONTAINED_TERMS,
    NUMERIC_CODES,
    NUMERIC_PHRASES,
)

# The digits and symbols that stand for one letter in a disguised name.
LOOK_ALIKES = str.maketrans("03457@$", "oeastas")

# The ones that can be an i or an l ("Hit1er", "H1tler", "H!tler", "H|tler"): the pattern of a
# term takes any of them where the term has one of these letters.
AMBIGUOUS_LETTERS = {"i": "[i1!|]", "l": "[l1!|]"}

# Removed from the name: they sit between the letters of a term and hide it. Format (Cf: zero
# width, soft hyphen, bidi, BOM, tags), combining marks (Mn: U+034F, the variation selectors, the
# Mongolian ones), what has no meaning yet (Cn) and the fillers that no category tells apart.
DROPPED_CATEGORIES = frozenset({"Cf", "Mn", "Cn"})
FILLERS = frozenset(FILLER_CODE_POINTS)
# Line and paragraph separators (Zl, Zp) and the controls that are not a space (Cc, see
# `_is_breaking`) bend the text: the name is checked with them removed (they hide a term) and
# again with them as a space (they separate two words).
BREAKING_CATEGORIES = frozenset({"Zl", "Zp"})

# The most characters a single character may become in NFKD (a Hangul syllable is 3). A ligature
# that would grow past it (U+FDFA becomes 18) is a space: no term is written with one, and it
# would make the text, and the time to search it, grow.
MAX_EXPANSION = 3

# How many loose letters in a row are read as one word ("h i t l e r").
MIN_LOOSE_RUN = 3

# A run of this many characters that can be an i or an l is cut before it is searched: three
# classes in a row ("pedofilia") would otherwise cost a time that grows with the square of it.
LONG_RUN = 7
LONG_RUN_KEEPS = 4

LETTERS_WITH_MARKS = "a-z1!|"
LETTERS_WITH_ONE = "a-z1"
LETTERS_ONLY = "a-z"
LONG_RUN_OF_MARKS = re.compile(r"[1!|]{%d,}" % LONG_RUN)
NOT_ALPHANUMERIC = re.compile(r"[^a-z0-9]+")


def _loose_letters(letters: str) -> re.Pattern:
    """Pattern of three letters or more, each one alone, with something that is not a letter
    between them: "h i t l e r", "h.i.t.l.e.r", "h_i_t_l_e_r".

    Args:
        letters (str): the characters of a regex class that count as a letter
    Returns:
        re.Pattern: the pattern
    """
    letter = f"[{letters}]"

    return re.compile(
        f"(?<!{letter}){letter}(?!{letter})"
        f"(?:[^{letters}]+{letter}(?!{letter})){{{MIN_LOOSE_RUN - 1},}}"
    )


LOOSE_WITH_MARKS = _loose_letters(LETTERS_WITH_MARKS)
LOOSE_WITH_ONE = _loose_letters(LETTERS_WITH_ONE)
NOT_A_LETTER_WITH_MARKS = re.compile(f"[^{LETTERS_WITH_MARKS}]")
NOT_A_LETTER_WITH_ONE = re.compile(f"[^{LETTERS_WITH_ONE}]")
LOOSE_LETTERS = _loose_letters(LETTERS_ONLY)
NOT_A_LETTER = re.compile(f"[^{LETTERS_ONLY}]")


@dataclass(frozen=True)
class Offense:
    """The term found in a name and the category it belongs to."""

    category: str
    term: str


def _is_breaking(char: str) -> bool:
    """Whether a character is a line or paragraph separator, or a control that is not a space."""
    category = unicodedata.category(char)

    return category in BREAKING_CATEGORIES or (category == "Cc" and not char.isspace())


def _is_dropped(char: str) -> bool:
    """Whether a character prints as nothing and goes away whatever is around it."""
    return unicodedata.category(char) in DROPPED_CATEGORIES or ord(char) in FILLERS


def _clean(text: str, spaced: bool) -> str:
    """The text without the characters that print as nothing or bend the text.

    The accent of a letter is not lost: it is a letter that NFKD takes apart afterwards.

    Args:
        text (str): the name as it was typed
        spaced (bool): True to put a space where a separator or a control was, False to remove it
    Returns:
        str: the text
    """
    kept = []

    for char in text:
        if _is_dropped(char):
            continue

        if _is_breaking(char):
            kept.append(" " if spaced else "")
        else:
            kept.append(char)

    return "".join(kept)


def _decompose(char: str) -> str:
    """NFKD of one character, or a space when it would become more than `MAX_EXPANSION`."""
    decomposed = unicodedata.normalize("NFKD", char)

    return decomposed if len(decomposed) <= MAX_EXPANSION else " "


def _fold(text: str) -> str:
    """Lowercase, without accent: the NFKD also turns full-width letters into plain ones.

    The dotless i of Turkish is an i here.

    Args:
        text (str): the name already cleaned with `_clean`
    Returns:
        str: the folded text
    """
    decomposed = "".join(
        _decompose(char) for char in text.casefold().replace("\u0131", "i")
    )

    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _letter(char: str) -> str:
    """The piece of a pattern for one letter of a term, repeated as many times as it is typed."""
    return AMBIGUOUS_LETTERS.get(char, re.escape(char)) + "+"


def _body(term: str) -> str:
    """The pattern of a term: each letter may repeat, an i or an l may be a mark or a one, and
    the words of a term are told apart by anything that is not a letter or a one."""
    return "[^a-z1]+".join("".join(_letter(char) for char in word) for word in term.split(" "))


def _behind(term: str) -> str:
    """Look-behind of the first letter: a run of letters is read from its start only, not tried
    again from each letter of it, which made a name of repeated letters cost a quadratic time."""
    first = term[0]

    return f"(?<!{AMBIGUOUS_LETTERS.get(first, re.escape(first))})"


def _build_terms() -> tuple[list, list]:
    """Prepare the patterns once.

    Returns:
        tuple: the terms that count inside a word and the whole-word terms, each as (pattern,
            category, term). A term may repeat its own letters ("niggger"), never fewer, so
            "Niger" is not "nigger".
    """
    contained = [
        (re.compile(_behind(term) + _body(term)), category, term)
        for term, category in CONTAINED_TERMS.items()
    ]
    whole = []

    for category, terms in CATEGORIES.items():
        for term in terms:
            if term.isascii():
                behind = _behind(term) if term[0] in AMBIGUOUS_LETTERS else ""
                pattern = "(?<![a-z1])" + behind + _body(term) + "(?![a-z1])"
                whole.append((re.compile(pattern), category, term))

    return contained, whole


CONTAINED, WHOLE = _build_terms()
SYMBOLS = [
    (category, term)
    for category, terms in CATEGORIES.items()
    for term in terms
    if not term.isascii()
]


def _cut(run: re.Match) -> str:
    """A run of marks cut short, see `cut_long_runs`."""
    marks = run.group()
    middle = "!" if set(marks[LONG_RUN_KEEPS:-1]) & {"!", "|"} else "1"

    return marks[:LONG_RUN_KEEPS] + middle + marks[-1]


def cut_long_runs(text: str) -> str:
    """The text with every long run of `1`, `!` and `|` cut to `LONG_RUN_KEEPS` + 2 characters.

    What a term can tell of a run is kept: how it begins, whether a mark that ends a word comes
    after the fourth, and how it ends.

    Args:
        text (str): the folded text
    Returns:
        str: the text, the same when there is no run of `LONG_RUN` characters or more
    """
    return LONG_RUN_OF_MARKS.sub(_cut, text)


def _texts(folded: str) -> list[str]:
    """The texts of a folded name to search, with the long runs of marks cut.

    The name as it is; the name with its loose letters joined; and the name with `!` and `|`
    as a space and its loose letters joined, twice: with the `1` as a letter (so "H! I! T! L!
    E! R!" is read as a word) and without it (so "Time 1! s h i t!", where the `1` is a number
    that stands before the letters, is too). The cut comes after the joining, which counts the
    letters.

    Args:
        folded (str): the name folded with `_fold`
    Returns:
        list[str]: the distinct texts
    """
    translated = folded.translate(LOOK_ALIKES)
    joined = LOOSE_WITH_MARKS.sub(
        lambda found: NOT_A_LETTER_WITH_MARKS.sub("", found.group()), translated
    )
    spaced = translated.replace("!", " ").replace("|", " ")
    joined_spaced = LOOSE_WITH_ONE.sub(
        lambda found: NOT_A_LETTER_WITH_ONE.sub("", found.group()), spaced
    )
    joined_letters = LOOSE_LETTERS.sub(
        lambda found: NOT_A_LETTER.sub("", found.group()), spaced
    )
    texts = []

    for text in (translated, joined, joined_spaced, joined_letters):
        text = cut_long_runs(text)

        if text not in texts:
            texts.append(text)

    return texts


def _find(name: str, spaced: bool) -> Optional[Offense]:
    """The first term found in a name read one way.

    Args:
        name (str): the name as it was typed
        spaced (bool): how the separators and controls are read, see `_clean`
    Returns:
        Optional[Offense]: the category and the term, None when nothing was found
    """
    clean = _clean(name, spaced)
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

    for text in _texts(folded):
        for patterns in (CONTAINED, WHOLE):
            for pattern, category, term in patterns:
                if pattern.search(text):
                    return Offense(category, term)

    return None


def find_offense(name: str) -> Optional[Offense]:
    """The first offensive term in a name, or None when it is clean.

    A term is a whole word of the name; a short list of terms (`CONTAINED_TERMS`) counts inside
    a word too. A letter of a term may be repeated ("Puuta") but never missing, so "Niger" (the
    country) is not "nigger" and "Hannigan" is not "nigga".

    shortcut: only the Latin alphabet is read, a look-alike from another one (Cyrillic "а")
    gets by; upgrade to a confusables table if it shows up.

    Args:
        name (str): the name as it was typed
    Returns:
        Optional[Offense]: the category and the term, None when nothing was found
    """
    found = _find(name, spaced=False)

    if found or not any(_is_breaking(char) for char in name):
        return found

    return _find(name, spaced=True)
