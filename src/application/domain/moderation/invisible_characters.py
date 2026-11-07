"""
@module: invisible characters

What prints as nothing, in one place: the public names refuse it and the filter of offensive names
sees through it.
"""

import unicodedata

# Letters and a symbol that print as blank and that no Unicode category tells from a real one: the
# Hangul fillers and the braille blank (all dots off). The Khmer ones (U+17B4, U+17B5) are combining
# marks (Mn), found by category.
FILLERS = frozenset(chr(code) for code in (0x3164, 0xFFA0, 0x115F, 0x1160, 0x2800))

# What a public name refuses: Cc (controls, the C1 ones and the tab and the line break too), Cf
# (zero width, soft hyphen, bidi, BOM, the tags), Zl and Zp (line and paragraph separators), Cs
# (a lone surrogate, which no UTF-8 can write) and the noncharacters. The zero width joiner is a Cf
# as well, but the compound emojis are built with it, so it is the one exception; there are three
# more, each with its condition (see `has_hidden_character`).
HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs"})
ZERO_WIDTH_JOINER = chr(0x200D)
ZERO_WIDTH_NON_JOINER = chr(0x200C)
LEFT_TO_RIGHT_MARK = chr(0x200E)
RIGHT_TO_LEFT_MARK = chr(0x200F)
DIRECTION_MARKS = (LEFT_TO_RIGHT_MARK, RIGHT_TO_LEFT_MARK)
BLACK_FLAG = chr(0x1F3F4)
CANCEL_TAG = chr(0xE007F)
# The most direction marks a name may have, in a name that has a letter written from right to left.
MAX_DIRECTION_MARKS = 2
# The blocks of the scripts written from right to left (Hebrew, Arabic and the blocks around them).
RIGHT_TO_LEFT_RANGES = ((0x0590, 0x08FF), (0xFB1D, 0xFDFF), (0xFE70, 0xFEFF))

# What a long text (a description, a bio) refuses besides: the controls that are not a tab, a line
# break or a carriage return, a lone surrogate, the noncharacters and the bidi that embed, override
# and isolate. The marks LRM and RLM, the joiner and U+2028/U+2029 (a line break) are allowed.
TEXT_CONTROLS_ALLOWED = frozenset("\t\n\r")
BIDI_CONTROLS = frozenset(chr(code) for code in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))

# What the filter of offensive names takes out of a name before it reads it, because it sits
# between the letters of a term and hides it: Cf, the combining marks (Mn: U+034F, the variation
# selectors, the Mongolian ones), what has no meaning yet (Cn) and the fillers above.
DROPPED_CATEGORIES = frozenset({"Cf", "Mn", "Cn"})
# Line and paragraph separators (and, in `is_breaking`, the controls that are not a space) bend the
# text: the filter reads the name with them removed and again with them as a space.
BREAKING_CATEGORIES = frozenset({"Zl", "Zp"})


def is_noncharacter(char: str) -> bool:
    """Whether a code point is a noncharacter: U+FDD0 to U+FDEF and the last two of each plane."""
    code = ord(char)

    return 0xFDD0 <= code <= 0xFDEF or (code & 0xFFFE) == 0xFFFE


def _is_tag(char: str) -> bool:
    """Whether a character is one of the tags that spell the subdivision of a flag."""
    return 0xE0020 <= ord(char) <= 0xE007E


def _is_right_to_left(char: str) -> bool:
    return any(low <= ord(char) <= high for low, high in RIGHT_TO_LEFT_RANGES)


def _is_letter_or_mark(char: str) -> bool:
    return unicodedata.category(char)[0] in "LM"


def _is_joiner_between_letters(value: str, at: int) -> bool:
    """Whether the ZWNJ at a position stands between two letters or marks, one of them not ASCII:
    in Persian and in Hindi it is part of the word ("می‌خواهم")."""
    before = value[at - 1] if at else ""
    after = value[at + 1] if at + 1 < len(value) else ""

    return (
        bool(before and after)
        and _is_letter_or_mark(before)
        and _is_letter_or_mark(after)
        and not (before.isascii() and after.isascii())
    )


def has_hidden_character(value: str) -> bool:
    """Whether a name has a character that prints as nothing or bends the text.

    The characters of `HIDDEN_CATEGORIES` and the noncharacters are hidden, except: the joiner of
    the emojis; a ZWNJ between two letters or marks of which one is not ASCII; at most two LRM or
    RLM, never at an edge, never two in a row, and only in a name that has a letter written from
    right to left; and the tags that end the flag of a subdivision (U+1F3F4, tags, U+E007F).

    Args:
        value (str): the name, as it came: NEL and the line separators count as whitespace for
            `strip`, which would otherwise take them off the edges and let them by
    Returns:
        bool: True when there is one
    """
    size = len(value)
    marks = 0
    at = 0

    while at < size:
        char = value[at]

        if char == BLACK_FLAG:
            end = at + 1

            while end < size and _is_tag(value[end]):
                end += 1

            if end > at + 1 and end < size and value[end] == CANCEL_TAG:
                at = end + 1
                continue
        elif char == ZERO_WIDTH_NON_JOINER:
            if not _is_joiner_between_letters(value, at):
                return True

            at += 1
            continue
        elif char in DIRECTION_MARKS:
            marks += 1

            if (
                marks > MAX_DIRECTION_MARKS
                or at in (0, size - 1)
                or value[at - 1] in DIRECTION_MARKS
                or not any(_is_right_to_left(other) for other in value)
            ):
                return True

            at += 1
            continue

        if char != ZERO_WIDTH_JOINER and (
            unicodedata.category(char) in HIDDEN_CATEGORIES or is_noncharacter(char)
        ):
            return True

        at += 1

    return False


def has_hidden_text_character(value: str) -> bool:
    """Whether a long text has a character that cannot be stored or that bends the text: a control
    that is not a tab, a line break or a carriage return (a NUL is an error of the database), a
    lone surrogate, a noncharacter, or a bidi that embeds, overrides or isolates.

    Args:
        value (str): the text
    Returns:
        bool: True when there is one
    """
    return any(
        char in BIDI_CONTROLS
        or is_noncharacter(char)
        or unicodedata.category(char) == "Cs"
        or (unicodedata.category(char) == "Cc" and char not in TEXT_CONTROLS_ALLOWED)
        for char in value
    )


def is_breaking(char: str) -> bool:
    """Whether a character is a line or paragraph separator, or a control that is not a space."""
    category = unicodedata.category(char)

    return category in BREAKING_CATEGORIES or (category == "Cc" and not char.isspace())


def is_dropped(char: str) -> bool:
    """Whether a character prints as nothing and goes away whatever is around it."""
    return unicodedata.category(char) in DROPPED_CATEGORIES or char in FILLERS


def is_gap(char: str) -> bool:
    """Whether a character that prints as a blank of its own (the fillers, a code point with no
    meaning yet) may also stand between two words: "Maria" + U+3164 + "Puta" looks like two."""
    return char in FILLERS or unicodedata.category(char) == "Cn"
