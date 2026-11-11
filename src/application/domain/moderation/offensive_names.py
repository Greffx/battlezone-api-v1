"""
@module: offensive names

Finds an offensive term in a public name (player, organizer, store, tournament, decklist,
account), the way a person would disguise it: accents, digits for letters, repeated letters,
loose letters, invisible characters and a term stuck to another word.

The text is not rewritten into readings: `1`, `!` and `|` stay in it, and the pattern of each term
lets an `i` or an `l` be any of them. There is no cap to hide behind.
"""

import re
import time
import unicodedata
from dataclasses import dataclass
from functools import partial
from typing import Callable, Optional

from application.domain.moderation.invisible_characters import is_breaking, is_dropped, is_gap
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

# The most characters a single character may become in NFKD (a Hangul syllable is 3). A ligature
# that would grow past it (U+FDFA becomes 18) is read as nothing in one reading of the name and
# as a space in the other: no term is written with one, and it would make the text, and the time
# to search it, grow.
MAX_EXPANSION = 3

# How many loose letters in a row are read as one word ("h i t l e r").
MIN_LOOSE_RUN = 3

# A run of this many characters that can be an i or an l is cut before it is searched: three
# classes in a row ("pedofilia") would otherwise cost a time that grows with the square of it.
LONG_RUN = 7
LONG_RUN_KEEPS = 4

# A loose run ("A p u t a") may have a letter or two of its own before or after the term: the run
# is also read without up to STRAYS letters at each end, when it is short enough to hold a term
# (no term is longer than LOOSE_TERM_MAX letters).
STRAYS = 2
LOOSE_TERM_MAX = 20

# A word of this many letters or fewer is a piece of a bigger one: "Hit ler", "Pe do fi lo".
SHORT_PIECE = 3
# Two short words that are a real phrase and not the two halves of a term: they are not joined.
UNJOINED_PHRASES = frozenset({("via", "do")})

# The most characters a text is searched for: the fields hold themselves to 255 or 1000 before the
# filter reads them, and a longer one is a mistake of the caller, not a text to read.
MAX_SEARCHED = 2000

# To tell where in a long text the term is, the text is cut in this many pieces and the piece in
# which the shortest refused beginning of it ends is shown (with the characters before it that a
# term starting in the piece before may take: twice the longest term, for one spelled letter by
# letter). A cut falls on the next blank within `LOCATE_EXTEND` characters, so that a beginning
# never ends in the middle of a word. It is a courtesy of the screen: it gives up when it takes
# more than the budget, in seconds.
LOCATE_CHUNKS = 16
LOCATE_LEAD = 2 * max(
    len(term)
    for terms in (*CATEGORIES.values(), CONTAINED_TERMS)
    for term in terms
    if term.isascii()
)
LOCATE_EXTEND = 20
LOCATE_BUDGET = 0.06
BLANK = re.compile(r"\s")

LETTERS_WITH_MARKS = "a-z1!|"
LETTERS_WITH_ONE = "a-z1"
LETTERS_ONLY = "a-z"
LONG_RUN_OF_MARKS = re.compile(r"[1!|]{%d,}" % LONG_RUN)
NOT_ALPHANUMERIC = re.compile(r"[^a-z0-9]+")
# What no pattern reads: any run of it is one space, so a name of 255 odd characters is a text of
# 255 at most.
OTHER_RUNS = re.compile(r"[^a-z0-9!|@$]+")
# A mark that closes a word ("j | g a b o o!") is not one of its letters.
TRAILING_MARKS = re.compile(r"(?<=[a-z0-9])[!|]+(?=\s|$)")

# Letters that NFKD does not take apart into a Latin one: the negative circled and squared
# letters, the regional indicators and the small capitals (x has none, it is the plain x).
SMALL_CAPITALS = (
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏ"
    "ᴘꞯʀꜱᴛᴜᴠᴡxʏᴢ"
)
LATIN_LOOKALIKES = {
    **{first + n: 97 + n for first in (0x1F150, 0x1F170, 0x1F1E6) for n in range(26)},
    **{ord(char): 97 + n for n, char in enumerate(SMALL_CAPITALS)},
}

# Cyrillic and Greek letters that look like a Latin one. They are read as that one only inside a
# word that already has a Latin letter: a name in Cyrillic or Greek is left as it is.
OTHER_LETTERS = "аеорсухіјѕһԁԛԝнкмтв" "αονιρυτκβηχ"
LATIN_LETTERS = "aeopcyxijshdqwhkmtb" "aovipytkbnx"
SCRIPT_LOOKALIKES = {
    **{ord(other): latin for other, latin in zip(OTHER_LETTERS, LATIN_LETTERS)},
    **{ord(other.upper()): latin for other, latin in zip(OTHER_LETTERS, LATIN_LETTERS)},
}
OTHER_ALPHABET = re.compile(r"[Ͱ-ϿЀ-ԯ]")
LATIN_LETTER = re.compile(r"[A-Za-z]")

# The characters an i or an l can be written as, for the pairs of letters.
AMBIGUOUS_CHARACTERS = {"i": "i1!|", "l": "l1!|"}

# Real words that read as a term only when a digit or a mark stands for a letter: the whole match
# has to be one of them, alone in its word ("Sieg He11" is still found by the two-word term).
# Each is a decision of the owner of the list, easy to take back: delete the word here.
ALLOWED_WORDS = frozenset({"fodder", "he11", "he!!", "he||", "hei!", "hei1"})
TOKEN_CHAR = re.compile(r"[a-z0-9!|]")
TOKEN = re.compile(r"[a-z0-9!|]+")

# "hei" and then only digits, two or more ("Hei11", "Hei123", "Hei2024"), is a name and not the
# disguise of "heil" (a decision of the owner, easy to take back: delete the pattern). Not when the
# digits have a number of the hate codes in them ("Hei88", "Hei1488"): that one is refused even
# where the digits alone would not be (see `_find`). "Hei1" and a letter among the digits stay as
# they were.
HEI_AND_DIGITS = re.compile(r"hei[0-9]{2,}")
HATE_NUMBERS = re.compile(r"14|18|88")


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
        # The `+` of the separator and the lookahead of the first letter are the same thing said
        # twice: the `[^letters]+` that follows already forbids a letter right after it, and the
        # `(?!letter)` after each letter already forbids a separator of nothing.
        f"(?<!{letter}){letter}"
        f"(?:[^{letters}]+{letter}(?!{letter})){{{MIN_LOOSE_RUN - 1},}}"
    )


LOOSE_WITH_MARKS = _loose_letters(LETTERS_WITH_MARKS)
LOOSE_WITH_ONE = _loose_letters(LETTERS_WITH_ONE)
LOOSE_ONLY = _loose_letters(LETTERS_ONLY)
NOT_A_LETTER_WITH_MARKS = re.compile(f"[^{LETTERS_WITH_MARKS}]")
NOT_A_LETTER_WITH_ONE = re.compile(f"[^{LETTERS_WITH_ONE}]")
NOT_A_LETTER_ONLY = re.compile(f"[^{LETTERS_ONLY}]")


@dataclass(frozen=True)
class Offense:
    """The term found in a name and the category it belongs to."""

    category: str
    term: str


def _is_allowed(text: str, found: re.Match, hei_and_digits: set) -> bool:
    """Whether a match is a word that is allowed, standing alone and not part of a longer word:
    one of `ALLOWED_WORDS`, or one of the `hei_and_digits` of the name.

    Args:
        text (str): the text that was searched
        found (re.Match): the match of a term
        hei_and_digits (set): the words "hei" and digits of the name, as they read in a text
    Returns:
        bool: True when the match is not an offense
    """
    before = text[max(found.start() - 1, 0) : found.start()]

    if TOKEN_CHAR.match(before):
        return False

    after = text[found.end() : found.end() + 1]

    if found.group() in ALLOWED_WORDS and not TOKEN_CHAR.match(after):
        return True

    word = TOKEN.match(text, found.start())

    return word is not None and word.group() in hei_and_digits


def _join(not_a_letter: re.Pattern, strays: list, found: re.Match) -> str:
    """A run of loose letters as one word. The readings of it without the stray letters at its
    ends ("A p u t a" is "aputa" and "puta") go to `strays`, to be put after the text: next to
    the words around the run they would come between them and a term of two words ("D i r t y
    Jew").

    Args:
        not_a_letter (re.Pattern): what is not a letter in this reading
        strays (list): where the readings without the stray letters are collected
        found (re.Match): the run
    Returns:
        str: the run as one word
    """
    letters = not_a_letter.sub("", found.group())
    size = len(letters)

    if size <= LOOSE_TERM_MAX + 2 * STRAYS:
        for head in range(STRAYS + 1):
            for tail in range(STRAYS + 1):
                if (head or tail) and MIN_LOOSE_RUN <= size - head - tail <= LOOSE_TERM_MAX:
                    strays.append(letters[head : size - tail])

    return letters


def _read_runs(pattern: re.Pattern, not_a_letter: re.Pattern, text: str) -> str:
    """The text with its loose runs joined, and the readings of the runs after it."""
    strays = []
    joined = pattern.sub(partial(_join, not_a_letter, strays), text)

    return " ".join([joined, *dict.fromkeys(strays)]) if strays else joined


def _glue(text: str, typed: str) -> str:
    """The words with the short pieces joined: "Hit ler", "Hi tler" and "Pe do fi lo" are one
    word, "Time Pu ta" is "Time Puta". A run of short words is joined first; a piece that is
    still short joins the word after it. Only words made of letters are joined, and a digit or
    a symbol that stands alone is a number or a sign, not a piece ("5 hit", "Shi 7"); a digit
    inside a word of letters is a letter written as a digit ("H*7 l**").

    Args:
        text (str): the folded text, the digits and signs read as the letters they stand for
        typed (str): the same text before they were read as letters
    Returns:
        str: the text with the pieces joined
    """
    pieces = []

    for word, original in zip(text.split(" "), typed.split(" ")):
        # Read as letters only AND typed with at least one letter: "H*7 l**" is two pieces (the 7
        # is a leet letter inside a word), "5 hit" is not (the 5 stands alone).
        alpha = word.isalpha() and any(char.isalpha() for char in original)
        short = alpha and len(word) <= SHORT_PIECE

        if pieces and short and pieces[-1][1] and (pieces[-1][0][-1], word) not in UNJOINED_PHRASES:
            pieces[-1][0].append(word)
        else:
            pieces.append(([word], short, alpha))

    glued = []

    for parts, _, alpha in pieces:
        word = "".join(parts)
        small = alpha and len(word) <= SHORT_PIECE

        if glued and glued[-1][1] and alpha and (glued[-1][0][-1], word) not in UNJOINED_PHRASES:
            glued[-1][0].append(word)
            glued[-1][1] = False
        else:
            glued.append([[word], small])

    return " ".join("".join(parts) for parts, _ in glued)


def _clean(text: str, spaced: bool) -> str:
    """The text without the characters that print as nothing or bend the text.

    The accent of a letter is not lost: it is a letter that NFKD takes apart afterwards.

    Args:
        text (str): the name as it was typed
        spaced (bool): True to put a space where a separator, a control, a filler or a code point
            with no meaning was, False to remove it
    Returns:
        str: the text
    """
    kept = []

    for char in text:
        if is_dropped(char):
            if spaced and is_gap(char):
                kept.append(" ")
        elif is_breaking(char):
            kept.append(" " if spaced else "")
        else:
            kept.append(char)

    return "".join(kept)


def grows_in_nfkd(char: str) -> bool:
    """Whether NFKD would make a character grow past `MAX_EXPANSION`."""
    return len(unicodedata.normalize("NFKD", char)) > MAX_EXPANSION


def spells_letters(char: str) -> bool:
    """Whether a sign (not a letter or a mark) is NFKD of two or three ASCII letters: TM, kg, No."""
    if char.isascii():
        return False

    decomposed = unicodedata.normalize("NFKD", char)

    return (
        1 < len(decomposed) <= MAX_EXPANSION
        and decomposed.isascii()
        and unicodedata.category(char)[0] not in "LM"
    )


def _decompose(char: str, spaced: bool) -> str:
    """NFKD of one character; when it would become more than `MAX_EXPANSION`, a space (`spaced`)
    or nothing, the two ways the name is read, like a line separator. A sign that spells letters
    (TM, kg, No.) is a word of its own in one reading ("Puta" + TM is "puta tm") and part of the
    word around it in the other (the sign in the middle of a term)."""
    decomposed = unicodedata.normalize("NFKD", char)

    if len(decomposed) <= MAX_EXPANSION:
        if spaced and spells_letters(char):
            return f" {decomposed} "

        return decomposed

    return " " if spaced else ""


def _read_lookalikes(text: str) -> str:
    """The text with the letters of another alphabet that pass for a Latin one read as it, in
    the words that mix both ("Hіtler" with a Cyrillic "і")."""
    words = []

    for word in text.split(" "):
        if OTHER_ALPHABET.search(word) and LATIN_LETTER.search(word):
            word = word.translate(SCRIPT_LOOKALIKES)

        words.append(word)

    return " ".join(words)


def _fold(text: str, spaced: bool = False) -> str:
    """Lowercase, without accent: the NFKD also turns full-width letters into plain ones.

    The dotless i of Turkish is an i here. The case is folded again after the NFKD, which turns a
    mathematical or squared capital letter into an ASCII capital.

    Args:
        text (str): the name already cleaned with `_clean`
        spaced (bool): what a ligature that grows too much becomes, see `_decompose`
    Returns:
        str: the folded text
    """
    lowered = _read_lookalikes(text).casefold().translate(LATIN_LOOKALIKES).replace("ı", "i")
    # The second case fold is kept for the capitals the NFKD makes; `lower()` would give the same
    # text here (the first fold already took the few characters in which the two differ).
    decomposed = "".join(_decompose(char, spaced) for char in lowered).casefold()
    letters = "".join(char for char in decomposed if not unicodedata.combining(char))

    return OTHER_RUNS.sub(" ", letters)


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


def _required(term: str) -> frozenset:
    """The letters a text must have for the term to be in it: the ones of the term, but the i and
    the l, which a text may write as a mark or a one."""
    return frozenset(char for char in term if char.isalpha() and char not in "il")


def _pairs(term: str) -> tuple:
    """The pairs of neighbour letters of a term, each as the set of two-character texts that can
    stand for it: the letter of a term may repeat and an i or an l may be a mark or a one, but
    where the first letter ends the second begins, and those two characters sit side by side.

    Args:
        term (str): the term, in lowercase
    Returns:
        tuple: one frozenset of two-character strings for each pair of letters of one word
    """
    pairs = []

    for word in term.split(" "):
        for first, second in zip(word, word[1:]):
            firsts = AMBIGUOUS_CHARACTERS.get(first, first)
            seconds = AMBIGUOUS_CHARACTERS.get(second, second)
            pairs.append(frozenset(one + two for one in firsts for two in seconds))

    return tuple(pairs)


def _build_terms() -> tuple[list, list]:
    """Prepare the patterns once.

    Returns:
        tuple: the terms that count inside a word and the whole-word terms, each as (pattern,
            category, term, required letters, pairs of letters). A term may repeat its own letters
            ("Puuta"), never fewer, so "Niger" is not the six-letter slur. A whole-word term
            ends where no letter follows: a one that closes the name is a number ("Puta1"), a one
            before a letter is part of a word ("Ass1stant").
    """
    contained = [
        (re.compile(_behind(term) + _body(term)), category, term, _required(term), _pairs(term))
        for term, category in CONTAINED_TERMS.items()
    ]
    whole = []

    for category, terms in CATEGORIES.items():
        for term in terms:
            if term.isascii():
                behind = _behind(term) if term[0] in AMBIGUOUS_LETTERS else ""
                pattern = "(?<![a-z1])" + behind + _body(term) + "(?!1*[a-z])"
                whole.append((re.compile(pattern), category, term, _required(term), _pairs(term)))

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

    Six, each one there because a disguise passes without it:
    1. the name as it is;
    2. with its loose letters joined, `1`, `!` and `|` counting as letters ("H1 t l e r");
    3. with `!` and `|` as a space and the loose letters joined, `1` counting as a letter ("H! I!
       T! L! E! R!" is a word);
    4. the same without the `1` as a letter ("Time 1! s h i t!": the `1` is a number before them);
    5. with the marks that close a word taken off before the loose letters are joined ("j | g a
       b o o!");
    6. with the short pieces glued ("Hit ler", "Hit.ler", "Pe do fi lo").
    The loose runs are also read without the letters strayed at their ends ("A p u t a"). The
    cut comes after the joining, which counts the letters.

    Args:
        folded (str): the name folded with `_fold`
    Returns:
        list[str]: the distinct texts
    """
    translated = folded.translate(LOOK_ALIKES)
    joined = _read_runs(LOOSE_WITH_MARKS, NOT_A_LETTER_WITH_MARKS, translated)
    spaced = translated.replace("!", " ").replace("|", " ")
    joined_spaced = _read_runs(LOOSE_WITH_ONE, NOT_A_LETTER_WITH_ONE, spaced)
    joined_only = _read_runs(LOOSE_ONLY, NOT_A_LETTER_ONLY, spaced)
    bare = TRAILING_MARKS.sub("", translated)
    joined_bare = _read_runs(LOOSE_WITH_MARKS, NOT_A_LETTER_WITH_MARKS, bare)
    glued = _glue(translated, folded)
    texts = []

    for text in (translated, joined, joined_spaced, joined_only, joined_bare, glued):
        text = cut_long_runs(text)

        if text not in texts:
            texts.append(text)

    return texts


def _find(name: str, spaced: bool, numbers: bool) -> Optional[Offense]:
    """The first term found in a name read one way.

    Args:
        name (str): the name as it was typed
        spaced (bool): how the separators, controls and fillers are read, see `_clean`
        numbers (bool): whether the numbers that are a code (1488) count
    Returns:
        Optional[Offense]: the category and the term, None when nothing was found
    """
    clean = _clean(name, spaced)
    folded = _fold(clean, spaced)

    # Symbols with no letter in them are searched in the text as it came.
    for category, term in SYMBOLS:
        if term in clean:
            return Offense(category, term)

    tokens = NOT_ALPHANUMERIC.split(folded)
    hei_and_digits = {token for token in tokens if HEI_AND_DIGITS.fullmatch(token)}

    if numbers:
        for token in hei_and_digits:
            if HATE_NUMBERS.search(token):
                return Offense("nazism", token)

        for code in tokens:
            if code in NUMERIC_CODES:
                return Offense(NUMERIC_CODES[code], code)

        spoken = " ".join(["", *tokens, ""])

        for phrase, category in NUMERIC_PHRASES.items():
            if f" {phrase} " in spoken:
                return Offense(category, phrase)

    # The text is read with the digits turned into letters: so are these words.
    translated_digits = {
        token.translate(LOOK_ALIKES)
        for token in hei_and_digits
        if not HATE_NUMBERS.search(token)
    }

    for text in _texts(folded):
        # Speed, not meaning: `present`, `required` and `pairs` only skip the patterns that cannot
        # match. Without them, for the contained and the whole-word terms alike, the same terms are
        # found, slower.
        present = set(text)
        neighbours = {text[at : at + 2] for at in range(len(text) - 1)}

        for patterns in (CONTAINED, WHOLE):
            for pattern, category, term, required, pairs in patterns:
                # A term whose letters, or whose neighbour letters, are not all in the text
                # cannot be in it: most of the patterns are left without being run.
                if required <= present and all(not pair.isdisjoint(neighbours) for pair in pairs):
                    for found in pattern.finditer(text):
                        if not _is_allowed(text, found, translated_digits):
                            return Offense(category, term)

    return None


def find_offense(name: str, numbers: bool = True) -> Optional[Offense]:
    """The first offensive term in a name, or None when it is clean.

    A term is a whole word of the name; a short list of terms (`CONTAINED_TERMS`) counts inside
    a word too. A letter of a term may be repeated ("Puuta") but never missing, so "Niger" (the
    country) is not the six-letter slur and "Hannigan" is not its five-letter form.

    shortcut: the letters of other alphabets that look like a Latin one are read only inside a
    word that has a Latin letter (`SCRIPT_LOOKALIKES`), and the circled, squared and small-capital
    forms by a table; a letter that does not look Latin, and the complete table of confusables,
    are not read. Upgrade to a confusables table if it shows up.

    Args:
        name (str): the name as it was typed
        numbers (bool): False not to count the numbers that are a code ("1488"): in an address or
            a price they are a number
    Returns:
        Optional[Offense]: the category and the term, None when nothing was found
    """
    if len(name) > MAX_SEARCHED:
        raise ValueError(f"A text of {len(name)} characters is too long to be searched.")

    found = _find(name, spaced=False, numbers=numbers)

    if found or not any(
        is_breaking(char) or is_gap(char) or grows_in_nfkd(char) or spells_letters(char)
        for char in name
    ):
        return found

    return _find(name, spaced=True, numbers=numbers)


def find_offense_in_text(text: str) -> Optional[Offense]:
    """The first offensive term in a long text, or None when it is clean.

    The same terms and disguises as a name, with one difference: the numbers that are a code
    ("1488", "14 88") do not count, because an address or a price is full of numbers. The text is
    read whole: a term is never cut in two by a window, whatever stands between its letters.

    Args:
        text (str): the text as it was typed
    Returns:
        Optional[Offense]: the category and the term, None when nothing was found
    Raises:
        ValueError: the text is longer than `MAX_SEARCHED`; the schemas hold it to its own limit
            first
    """
    return find_offense(text, numbers=False)


def locate_offense(
    text: str, budget: float = LOCATE_BUDGET, clock: Callable[[], float] = time.perf_counter
) -> Optional[dict]:
    """Where in a long text the term is: the piece of it, of a sixteenth of the text, in which the
    shortest beginning of the text that is refused ends.

    The beginning of a text that is refused is refused for every longer one (a beginning ends at a
    blank, never in the middle of a word), so the piece is found by halving the sixteen of them, in
    four calls of the filter. The piece is checked before it is given: if the filter does not
    refuse it by itself, there is no answer.

    Args:
        text (str): a text that `find_offense_in_text` refuses
        budget (float): the most it may take, in seconds; past it there is no answer
        clock (Callable[[], float]): the clock, for a test to hold the time
    Returns:
        Optional[dict]: `excerpt` (the piece, with `LOCATE_LEAD` characters before it) and `end`
            (where the piece ends in the text), None when the text is not refused or the budget
            ended
    """
    started = clock()
    size = len(text)
    step = max(1, -(-size // LOCATE_CHUNKS))
    low, high = 0, -(-size // step)

    def cut(at: int) -> int:
        """The next blank within `LOCATE_EXTEND` characters of the point, or the point itself."""
        at = min(size, at)
        blank = BLANK.search(text, at, min(size, at + LOCATE_EXTEND))

        return blank.start() if blank else at

    while low < high:
        if clock() - started > budget:
            return None

        middle = (low + high) // 2

        if find_offense_in_text(text[: cut((middle + 1) * step)]):
            high = middle
        else:
            low = middle + 1

    if low * step >= size:
        return None

    end = cut((low + 1) * step)
    excerpt = text[max(0, low * step - LOCATE_LEAD) : end]

    if clock() - started > budget or not find_offense_in_text(excerpt):
        return None

    return {"excerpt": excerpt, "end": end}
