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
# (zero width, soft hyphen, bidi, BOM, the tags), Zl and Zp (line and paragraph separators) and Cs
# (a lone surrogate, which no UTF-8 can write). The zero width joiner is a Cf as well, but the
# compound emojis are built with it, so it is the one exception.
HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs"})
ZERO_WIDTH_JOINER = chr(0x200D)

# What the filter of offensive names takes out of a name before it reads it, because it sits
# between the letters of a term and hides it: Cf, the combining marks (Mn: U+034F, the variation
# selectors, the Mongolian ones), what has no meaning yet (Cn) and the fillers above.
DROPPED_CATEGORIES = frozenset({"Cf", "Mn", "Cn"})
# Line and paragraph separators (and, in `is_breaking`, the controls that are not a space) bend the
# text: the filter reads the name with them removed and again with them as a space.
BREAKING_CATEGORIES = frozenset({"Zl", "Zp"})


def has_hidden_character(value: str) -> bool:
    """Whether a text has a character of `HIDDEN_CATEGORIES` (the joiner of the emojis apart).

    Args:
        value (str): the text, as it came: NEL and the line separators count as whitespace for
            `strip`, which would otherwise take them off the edges and let them by
    Returns:
        bool: True when there is one
    """
    return any(
        char != ZERO_WIDTH_JOINER and unicodedata.category(char) in HIDDEN_CATEGORIES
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
