"""
@module: test_offensive_names
"""

import inspect
import itertools
import threading
import time
import timeit
import unicodedata
from unittest import TestCase
from unittest.mock import MagicMock, patch

from application.domain.moderation import offensive_names
from application.domain.moderation.offensive_names import (
    ALLOWED_WORDS,
    CONTAINED,
    LOCATE_BUDGET,
    LOCATE_CHUNKS,
    LOCATE_EXTEND,
    LOCATE_LEAD,
    MAX_SEARCHED,
    UNJOINED_PHRASES,
    _decompose,
    _find,
    _fold,
    _glue,
    _pairs,
    _texts,
    cut_long_runs,
    find_offense,
    find_offense_in_text,
    locate_offense,
    spells_letters,
)
from application.domain.moderation.offensive_terms import (
    CATEGORIES,
    CONTAINED_TERMS,
    NUMERIC_CODES,
)


def cpu_times(function, repeat: int) -> list:
    """The time of the process (its CPU, not the wall clock) of each of `repeat` calls: the cost of
    the filter does not grow because other programs on the machine are using the processors."""
    return timeit.repeat(function, timer=time.process_time, number=1, repeat=repeat)


# Each way of dressing a term up: (name, category it must be found under).
DISGUISED = {
    "plain": ("Hitler", "nazism"),
    "upper case": ("HITLER", "nazism"),
    "accent": ("Hítler", "nazism"),
    "full width letters": ("\uff28\uff29\uff34\uff2c\uff25\uff32", "nazism"),
    "number for a letter": ("H1tl3r", "nazism"),
    "at sign for a letter": ("N@zi", "nazism"),
    "dollar for a letter": ("$hit", "profanity"),
    "all the swaps": ("H17L3R", "nazism"),
    "repeated letter": ("hiiitler", "nazism"),
    "repeated letters everywhere": ("fuuuuccckkk", "profanity"),
    "loose letters": ("h i t l e r", "nazism"),
    "dots between letters": ("h.i.t.l.e.r", "nazism"),
    "underscores between letters": ("h_i_t_l_e_r", "nazism"),
    "dashes between letters": ("h-i-t-l-e-r", "nazism"),
    "loose letters with swaps": ("h 1 t l 3 r", "nazism"),
    "stuck to a name": ("AdolfHitler99", "nazism"),
    "stuck on both sides": ("xXHitlerXx", "nazism"),
    "stuck to a digit": ("hitler1488", "nazism"),
    "among other words": ("Torneio do Hitler Oficial", "nazism"),
    "loose letters among other words": ("Loja H I T L E R Cards", "nazism"),
    "stuck nazista": ("xXNazistaXx", "nazism"),
    "whole word nazi": ("Nazi Cards", "nazism"),
    "two words": ("Sieg Heil", "nazism"),
    "two words in capitals": ("WHITE POWER", "nazism"),
    "two words with a dot": ("white.power", "nazism"),
    "three words": ("vai tomar no cu", "profanity"),
    "heil": ("Heil", "nazism"),
    "ku klux klan": ("Ku Klux Klan", "nazism"),
    "ku klux klan stuck": ("KuKluxKlan", "nazism"),
    "numeric code alone": ("1488", "nazism"),
    "numeric code among words": ("Liga 1488", "nazism"),
    "numeric code in two numbers": ("14 88", "nazism"),
    "numeric code with a slash": ("14/88", "nazism"),
    "one is an l": ("Hit1er", "nazism"),
    "exclamation is an i": ("H!tler", "nazism"),
    "bar is an l": ("Hit|er", "nazism"),
    "bar is an i": ("H|tler", "nazism"),
    "exclamation after a term": ("Heil!", "nazism"),
    "zero width space": ("Hi\u200btler", "nazism"),
    "soft hyphen": ("Hi\u00adtler", "nazism"),
    "right to left override": ("Hit\u202eler", "nazism"),
    "word joiner": ("Hit\u2060ler", "nazism"),
    "byte order mark": ("Hit\ufeffler", "nazism"),
    "zero width space between loose letters": ("h\u200bi\u200bt\u200bl\u200be\u200br", "nazism"),
    "zero width space inside a symbol search": ("\u200b\u5350", "nazism"),
    "digit after the term": ("Nazi2", "nazism"),
    "runs of one ambiguous character": ("!!!!!! Hit1er", "nazism"),
    "run of ones": ("1111111 Hit1er", "nazism"),
    "run before an exclamation": ("!!!!!!H!tler", "nazism"),
    "runs of the same marks": ("!!!!H!tler", "nazism"),
    "ones before and inside": ("1111H1t1er", "nazism"),
    "two ambiguous characters in a term": ("H1t1er", "nazism"),
    "two exclamations in a term": ("H!t!er", "nazism"),
    "ones read as l": ("bu11sh1t", "profanity"),
    "term and exclamation": ("Puta!", "profanity"),
    "term and exclamation, short": ("Fdp!", "profanity"),
    "term and bar": ("Puta|", "profanity"),
    "repeated first letter": ("Puuta", "profanity"),
    "repeated first letter, short": ("Ffdp", "profanity"),
    "digit for a letter inside the term": ("Nazi5ta", "nazism"),
    "digit for a letter, nazismo": ("Nazi5mo", "nazism"),
    "term stuck to a word": ("Deck xxneonazi", "nazism"),
    "term stuck to a number": ("xxneonazi99", "nazism"),
    "plural listed": ("maricas", "homophobia"),
    "plural listed with a number": ("MARICAS 123", "homophobia"),
    "rune between runes": ("\u16cb\u200b\u16cb", "nazism"),
    "dotless i": ("H\u0131tler", "nazism"),
    "variation selector": ("Hi\ufe0ftler", "nazism"),
    "combining grapheme joiner": ("Hi\u034ftler", "nazism"),
    "hangul filler": ("Hi\u3164tler", "nazism"),
    "hangul choseong filler": ("Hi\u115ftler", "nazism"),
    "braille blank": ("Hi\u2800tler", "nazism"),
    "khmer inherent vowel": ("Hi\u17b4tler", "nazism"),
    "backspace": ("Hi\x08tler", "nazism"),
    "delete": ("Hi\x7ftler", "nazism"),
    "line separator": ("Hi\u2028tler", "nazism"),
    "mongolian selector": ("Hi\u180btler", "nazism"),
    "halfwidth hangul filler": ("Hi\uffa0tler", "nazism"),
    "variation selector supplement": ("Hi\U000e0100tler", "nazism"),
    "a run of ones read as heil": ("he111", "nazism"),
    "a long run read as heil": ("he!!!!!!!!", "nazism"),
    "heil in two words": ("Sieg He11", "nazism"),
    "heil and a one then a mark": ("he1!", "nazism"),
    "heil and a mark then a one": ("he!1", "nazism"),
    "heil and a bar then a one": ("he|1", "nazism"),
    "heil with a very long run": ("he" + "!" * 20, "nazism"),
    "i and l written as ones": ("Pedof11o", "grave_crime"),
    "i and l written as marks": ("Pedoph!!e", "grave_crime"),
    "two ls written as ones": ("Musso11ni", "nazism"),
    "camp written as ones": ("Treb11nka", "nazism"),
    "marks and a letter before the term": ("! ! ! ! H!tler", "nazism"),
    "bars and a letter before the term": ("| | | | H!tler", "nazism"),
    "many marks before the term": ("Fala! Oi! Ei! Hey! Hit1er", "nazism"),
    "marks after words before the term": ("Oi! Oi! Oi! Oi! n1gger", "racism"),
    "marks after words, leet": ("Oi! Oi! Oi! Oi! H1tl3r", "nazism"),
    "numbered words before the term": ("Time 1! Copa 2! Liga 3! Oi! Hit1er", "nazism"),
    "loose letters with marks": ("H! I! T! L! E! R!", "nazism"),
    "mark between two words of a term": ("Sieg!Heil", "nazism"),
    "mark for the letter of a word": ("preto !mundo", "racism"),
    "separator hides a term": ("Maria\u2028Puta", "profanity"),
    "paragraph separator hides a term": ("Maria\u2029Puta", "profanity"),
    "backspace between two words": ("Maria\x08Puta", "profanity"),
    "delete between two words": ("Maria\x7fPuta", "profanity"),
    "null between two words": ("Maria\x00Puta", "profanity"),
    "unassigned character": ("Hi\u2065tler", "nazism"),
    "unassigned character, noncharacter": ("Hi\ufff0tler", "nazism"),
    "unassigned character, plane 14": ("Hi\U000e0000tler", "nazism"),
    "paragraph separator inside": ("Hi\u2029tler", "nazism"),
    "hangul jungseong filler": ("Hi\u1160tler", "nazism"),
    "loose letters after a one and a mark": ("Time 1! s h i t!", "profanity"),
    "loose letters between bars after a one": ("Time 1! s|h|i|t", "profanity"),
    "loose letters, a long word, after a one": ("Time 1! a r r o m b a d a!", "profanity"),
    "loose letters after a one without a mark": ("Time 1 p u t a", "profanity"),
    "loose letters after a mark": ("! e s b o", "homophobia"),
    "loose letters with a mark that is an i": ("a d o l f h ! 7 l e r", "nazism"),
    "loose letters between marks": ("Oi! z y k l o n b!", "nazism"),
    "loose letters after a number": ("Copa 1 a r r o m b a d a", "profanity"),
    "loose letters of a term after a number": ("Copa 1 l e s b o", "homophobia"),
    "marks around a term": ("!esbo!", "homophobia"),
    "mark before a two-word term": ("Wow!aryan nat!on", "nazism"),
    "mark and a one before a term": ("Wow!1esbo", "homophobia"),
    "mark before a long term": ("Wow!imigr4nte de merda", "xenophobia"),
    "a mark between the words of a term": ("aryan" + "!" * 30 + "nation", "nazism"),
    "z before a term inside a word": ("Zhitler", "nazism"),
    "z before a term inside a word, with a number": ("xXzhitler99", "nazism"),
    "z before a term, stuck to a name": ("Adolfzhitler", "nazism"),
    "two spaces between the numbers": ("14  88", "nazism"),
    "marks between the numbers": ("Time 14!!88", "nazism"),
    "sharp s": ("Mu\u00dfolini", "nazism"),
    "sharp s in a swear word": ("A\u00dfhole", "profanity"),
    "invisible after a separator": ("Maria\u2028Pu\u200bta", "profanity"),
    "a ligature between two words": ("Maria\ufdfaPuta", "profanity"),
    "a one closing the name": ("Puta1", "profanity"),
    "many ones closing the name": ("Puta11", "profanity"),
    "a one closing a short term": ("Fdp1", "profanity"),
    "a one closing a name, after a mark": ("Oi! arrombada1", "profanity"),
    "mathematical script capitals": (
        "\U0001d4d7\U0001d4f2\U0001d4fd\U0001d4f5\U0001d4ee\U0001d4fb",
        "nazism",
    ),
    "mathematical bold capital": ("\U0001d407itler Store", "nazism"),
    "double struck capital": ("\u210ditler Shop", "nazism"),
    "mathematical fraktur capital": ("\U0001d57buta Games", "profanity"),
    "mathematical sans bold capital": ("\U0001d5e3uta TCG", "profanity"),
    "squared letters": ("\U0001f137\U0001f138\U0001f143\U0001f13b\U0001f134\U0001f141", "nazism"),
    "negative circled letters": (
        "\U0001f157\U0001f158\U0001f163\U0001f15b\U0001f154\U0001f161",
        "nazism",
    ),
    "negative squared letters": (
        "\U0001f177\U0001f178\U0001f183\U0001f17b\U0001f174\U0001f181",
        "nazism",
    ),
    "regional indicators": (
        "\U0001f1ed\U0001f1ee\U0001f1f9\U0001f1f1\U0001f1ea\U0001f1f7",
        "nazism",
    ),
    "small capitals": ("\u1d18\u1d1c\u1d1b\u1d00 Store", "profanity"),
    "cyrillic capital that looks Latin": ("\u041ditler", "nazism"),
    "cyrillic letter that looks Latin": ("H\u0456tler", "nazism"),
    "cyrillic a in a Latin word": ("Put\u0430", "profanity"),
    "a letter before the term": ("A p u t a", "profanity"),
    "a letter before the term, after a word": ("Time A p u t a", "profanity"),
    "a letter before a short term": ("a f d p", "profanity"),
    "letters around a term": ("A B p u t a Z", "profanity"),
    "letters and marks before the term": ("A! B! a r r o m b a d a!!", "profanity"),
    "a letter and a mark before the term": ("Oi! A! s h i t!", "profanity"),
    "a mark closing the last loose letter": ("j | g a b o o!", "racism"),
    "a mark closing the last loose letter, klan": ("k u k ! u x k l a n!", "nazism"),
    "loose letters between bars and dashes": ("p-|-r-o-c-a!", "profanity"),
    "loose letters between bars and dashes, viado": ("v-|-a-d-o!", "homophobia"),
    "a word cut in two": ("Hit ler", "nazism"),
    "a word cut in two, the other way": ("Hi tler", "nazism"),
    "a dot in the middle": ("Hit.ler", "nazism"),
    "a dash in the middle": ("Hit-ler", "nazism"),
    "an underscore in the middle": ("Hit_ler", "nazism"),
    "a no-break space in the middle": ("Hit\u00a0ler", "nazism"),
    "a tab in the middle": ("Hit\tler", "nazism"),
    "a middle dot in the middle": ("Hit\u00b7ler", "nazism"),
    "a vowel sign in the middle, Oriya": ("Hi\u0b48tler", "nazism"),
    "a vowel sign in the middle, Thai": ("Hi\u0e33tler", "nazism"),
    "a vowel sign in the middle, Tibetan": ("Hi\u0f43tler", "nazism"),
    "a vowel sign in the middle, Myanmar": ("Hi\u1026tler", "nazism"),
    "a vowel sign in the middle, Balinese": ("Hi\u1b3btler", "nazism"),
    "a private use character in the middle": ("Hi\ue000tler", "nazism"),
    "a term in four pieces": ("Pe do fi lo", "grave_crime"),
    "a term in three pieces": ("Ni gg er", "racism"),
    "a term cut in two after a word": ("Time Pu ta", "profanity"),
    "a filler between two words": ("Maria\u3164Puta", "profanity"),
    "a braille blank between two words": ("Maria\u2800Puta", "profanity"),
    "a long ligature in the middle": ("Hi\ufdfatler", "nazism"),
    "a code point with no meaning between two words": ("Heil\u2065kunde", "nazism"),
    "a noncharacter between two words": ("Xoxota\ufff0Cup", "profanity"),
    "two words of a term, one allowed word": ("Sieg He11", "nazism"),
    "a term and an allowed word": ("He11 Hitler", "nazism"),
    "an allowed word with letters after it": ("Hei!!ge", "nazism"),
    "a one after a letter with a mark": ("c u n t1", "profanity"),
    "a one after a letter, in the middle": ("Time A! n|i|g|g|a1", "racism"),
    "marks between letters, with a one": ("h!e!1!l", "nazism"),
    "marks between letters, nazi": ("n!a!z!1", "nazism"),
    "bar closing the letters": ("h e i |", "nazism"),
    "bar before the last letter": ("h e | l", "nazism"),
    "bars as the letters": ("b_u_l_l_s_h_|_t", "profanity"),
    "a separator in the middle of a term": ("tomar n\u2028o cu", "profanity"),
    "ones between the letters": ("p 1 u 1 t 1 a", "profanity"),
    "naz and a mark, no longer allowed": ("Naz!", "nazism"),
    "pak and a mark, no longer allowed": ("Pak!", "xenophobia"),
    "naz and a one": ("Naz1", "nazism"),
    "naz and digits": ("Naz123", "nazism"),
    "pak and a one": ("Pak1", "xenophobia"),
    "pak and digits": ("Pak123", "xenophobia"),
    "naz with a name after": ("Naz! Lucas", "nazism"),
    "naz after a word": ("Time Naz!", "nazism"),
    "naz in leet": ("n4z!", "nazism"),
    "pak in leet": ("p@k!", "xenophobia"),
    "allowed word stuck to a mark before": ("Wow!hei!", "nazism"),
    "allowed word with a digit after": ("fodder1", "profanity"),
    "allowed word with a one and a letter": ("Hei1l", "nazism"),
    "hei and digits with a letter among them": ("Hei12a", "nazism"),
    "hei and digits with a letter before them": ("Hei1l23", "nazism"),
    "hei and digits with a mark after them": ("Hei123!", "nazism"),
    "hei and digits after sieg": ("Sieg Hei123", "nazism"),
    "hei and digits with a term after them": ("Hei123 Hitler", "nazism"),
    "hei and the number 88": ("Hei88", "nazism"),
    "hei and the number 14": ("Hei14", "nazism"),
    "hei and the number 18": ("Hei18", "nazism"),
    "hei and the code 1488": ("Hei1488", "nazism"),
    "hei and the code 1488 in the middle": ("Hei2148832", "nazism"),
    "hei and 18 twice": ("Hei1881", "nazism"),
    "hei and the code with a name after": ("Hei88 Kim", "nazism"),
    "hei and the code in capitals": ("HEI1488", "nazism"),
    "hei and spaced digits": ("h e i11", "nazism"),
    "hei and digits next to the same glued to a digit": ("Hei123 9Hei123", "nazism"),
    "hei and digits with letters after them": ("Hei123abc", "nazism"),
    "hei and digits next to a hei and a letter": ("Hei123 Hei1l", "nazism"),
    "a sign that spells letters, trade mark": ("Puta\u2122", "profanity"),
    "a sign that spells letters, service mark": ("Puta\u2120", "profanity"),
    "a sign that spells letters, numero": ("Puta\u2116", "profanity"),
    "a sign that spells letters, kilogram": ("Puta\u338f", "profanity"),
    "a sign that spells letters, millimetre": ("Puta\u339c", "profanity"),
    "a sign that spells letters, cc": ("Puta\u33c4", "profanity"),
    "a sign that spells letters, after a term of four": ("Cunt\u33c3", "profanity"),
    "a term of two words with one spelled": ("D i r t y Jew", "racism"),
    "a term of four words with one spelled": ("Time go b a c k to your country", "xenophobia"),
    "a one at the end, with the mark before": ("j | g a b o o!!", "racism"),
    "a one at the end, with a letter after": ("j | g a b o o! x", "racism"),
    "unassigned character inside a term": ("Hitl\u0378er", "nazism"),
    "combining joiner inside a term": ("Hitl\u034fer", "nazism"),
    "variation selector inside a term": ("Hitl\ufe0fer", "nazism"),
    "braille blank inside a term": ("Hitl\u2800er", "nazism"),
    "halfwidth filler inside a term": ("Hitl\uffa0er", "nazism"),
    "mark before an allowed word": ("!he11", "nazism"),
    "bar before an allowed word": ("|he11", "nazism"),
    "greek chi in a Latin word": ("Xo\u03c7ota", "profanity"),
    "greek chi twice": ("\u03a7o\u03c7ota", "profanity"),
    "one letter in the end of a long term": ("A! p e d o p h i l i a X Y", "grave_crime"),
    "two letters at the end of a loose term": ("Oi! A p o r r a X Y", "profanity"),
    "three loose letters with marks": ("f!a!g", "homophobia"),
    "three loose letters with dots and a mark": ("f.d.p!", "profanity"),
    "loose letters with a z": ("A! B! z!y!k!l!o!n1", "nazism"),
    "loose letters with a z, after a one": ("Time A! z y k l o n1", "nazism"),
    "squared z": ("\U0001f13d\U0001f130\U0001f149\U0001f138", "nazism"),
    "a code of the numbers as a name": ("Time 1488", "nazism"),
    "two spelled words, one of them with a digit": ("k i l l a l 1 f a g s", "homophobia"),
    "pieces of exactly three letters": ("pu.tin.ha", "profanity"),
    "pieces of three letters, heil": ("sie gh eil", "nazism"),
    "pieces of three letters, the other term": ("goe.bbe.ls", "nazism"),
    "a separator inside a spaced term": ("w\u00a0affen ss", "nazism"),
    "a tab inside a term of several words": ("po\trnografia infantil", "grave_crime"),
    "a filler inside a term": ("pedo\u3164phile", "grave_crime"),
    "a control inside a long term": ("a\x08tirador de escola", "grave_crime"),
    "a control inside hitler": ("adolf hitl\x08er", "nazism"),
    "a filler inside hitler": ("adolfhitle\u1160r", "nazism"),
    "a private use character inside a term of two words": ("whi\ue000te supremacy", "nazism"),
    "a file separator inside a term of two words": ("neg\x1cro imundo", "racism"),
    "dots between the pieces of a term of two words": ("ar.yan.nation", "nazism"),
    "a vowel sign inside a term of two words": ("ma\u0903caco imundo", "racism"),
    "a no-break space inside a term of two words": ("Whi\u00a0te power", "nazism"),
    "a control inside a term": ("put\x1ca", "profanity"),
    "three loose letters": ("f d p", "profanity"),
    "four loose letters": ("n a z i", "nazism"),
    "racism with a number and repeated letters": ("niiigga", "racism"),
    "racism among marks": ("xXniggerXx", "racism"),
    "stuck repeated": ("AdolfHiiitler99", "nazism"),
    "stuck neonazi": ("OsNeonazistasDoBairro", "nazism"),
    "stuck mengele": ("DrMengeleOficial", "nazism"),
    "swastika": ("\u5350 Loja", "nazism"),
    "racism": ("n1gg3r", "racism"),
    "racism with repeated letters": ("Niggger", "racism"),
    "xenophobia": ("immigrant scum", "xenophobia"),
    "homophobia": ("f4gg0t", "homophobia"),
    "homophobia in portuguese": ("Viado", "homophobia"),
    "grave crime": ("pedófilo", "grave_crime"),
    "grave crime stuck": ("OPedofilo", "grave_crime"),
    "swearing in portuguese": ("Vai se fuder, caralho", "profanity"),
    "swearing short": ("fdp", "profanity"),
    "swearing repeated": ("Puuuta", "profanity"),
    "swearing with the swaps": ("p0rr4", "profanity"),
}

# Ordinary names and words that have a term inside them, or look like one.
COMMON = (
    "Nazaré",
    "Nazareth",
    "Pinto",
    "Cássio",
    "Rabelo",
    "Cunha",
    "Bocage",
    "Dick",
    "Kokoro",
    "Assunção",
    "Bastos",
    "Peniche",
    "Cuca",
    "Grelo",
    "Loja do Hitchcock",
    "Torneio Scunthorpe",
    "Shitake Cards",
    "Matheus Giovani",
    # Words that hold a term, a surname, a place.
    "Computador",
    "Enviado",
    "Niger",
    "Van Dyke",
    "Maine Coon",
    "Kike",
    "Ariano Suassuna",
    "Aryan Khan",
    "Cassandra",
    "Classic Cards",
    "Mongol Rally",
    # A term that sits inside a longer, ordinary word or name.
    "Nigeria",
    "Nigerian",
    "Nigerio",
    "Lucas Nigeria",
    "Copa Nigeria",
    "Hannigan",
    "Flanigan",
    "Branigan",
    "Lanigan",
    "Dunnigan",
    "Seamus Finnigan",
    "Kenji Tanigawa",
    "Nigam",
    "Nigatu",
    "Kunigami",
    "Shenanigans Cup",
    "Fagotti",
    "Fagottini",
    "Fagote Cup",
    "Boca de Fagote",
    # 88 is a number of a round, not a code; "kkkk" is laughter; Maricá is a city.
    "Torneio 88",
    "Rodada 88",
    "Liga 88",
    "Time 14 vs 88",
    "kkkk",
    "risadas kkkkkkk",
    "Torneio Maricá",
    "Marica Rossi",
    # A mark or a digit that could be a letter, in a name that is not a term.
    "Fala!",
    "Boa Noite!",
    "Pinto!",
    "Loja 1",
    "Cássio 1",
    # A word that holds the letters of a term, or a name that ends in a term (whole word only).
    "Whistler",
    "Whistler Cup",
    "Snow White Powerful",
    "Aryan Nationsx",
    "Niger Nigerian",
    "Copa 2014 88 jogadores",
    "Liga 114 886",
    "Mi11er",
    "Player1",
    "Pedro1",
    "Liga!",
    "1st Place",
    "Jo|o",
    "Mar1a",
    "Lucas!",
    # An accent is not hidden text, composed or taken apart, and neither is a real emoji.
    "Jos\u00e9",
    "\u00d1and\u00fa",
    "Maric\u00e1",
    "Jose\u0301",
    "Nu\u0303ez",
    "Fire \U0001f525\u2764\ufe0f Cup",
    "Torneio\nHitchcock",
    # Hell is not heil, and a one after a term is a number.
    "Hell",
    "Hello",
    "Ass1stant",
    "J. R. R. Tolkien",
    "H. P. Lovecraft",
    "A n a",
    "Time 1! a b c",
    "C. A. S. T. L. E",
    "atirador d!!!!!!e escola",
    "Fodder",
    "He11",
    "He!!",
    "He||",
    "Hei!",
    "Hei1",
    "Hei11",
    "Hei11 Kim",
    "Hei111",
    "Hei123",
    "Hei123 Kim",
    "Hei2024",
    "Hei1024",
    "Hei1000",
    "Hei1280",
    "HEI123",
    "Time Hei123 Cup",
    "Hei123 Hei123",
    "Hei1 Hei123",
    "Hei 123",
    "\U0001d4dc\U0001d4ea\U0001d4fb\U0001d4f2\U0001d4ea",
    "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645",
    "\u0421\u0430\u0440\u0430",
    "\u0414\u043c\u0438\u0442\u0440\u0438\u0439",
    "\u0391\u03bb\u03ad\u03be\u03b1\u03bd\u03b4\u03c1\u03bf\u03c2",
    "\u041c\u0430\u0440\u0438\u044f Silva",
    "Anna \u041f\u0435\u0442\u0440\u043e\u0432\u0430",
    "Alex \u0410\u043b\u0435\u043a\u0441",
    "Wow!|esbo",
    "neo !1|!1|!1nazi",
    "filha da !1|!1|!1puta",
    "A! B! C!",
    # A ligature is a space, not a reason to refuse: a name with the blessing after the name of the
    # Prophet is common.
    "\u0645\u062d\u0645\u062f \ufdfa",
    "Muhammad \ufdfa",
    "\uae40\ubbfc\uc900",
    "\u2167 Team",
    "Lu\u2153 Silva",
    # A separator or a control between two words is not a term, and a soft hyphen copied from a
    # web page is not hidden text.
    "Jos\u00e9\u2028Silva",
    "Ana\x08Paula",
    "Com\u00adputa\u00addor",
    "Illidan",
    "Lilian",
    "Bill Gates",
    "Copa 2026!!!",
    # The joiner of a compound emoji is not hidden text.
    "\U0001f469\u200d\U0001f469\u200d\U0001f467 Familia",
    # Numbers are only a code when they are the whole word.
    "Player884",
    "Torneio 2025",
    "Copa 7 4 5",
    "Liga 14",
    "Loja 148",
    "Ana M R Silva",
    "K",
    "Ash Ketchum",
)


class TestOffensiveNames(TestCase):
    """The filter finds the disguise without refusing a real person"""

    def test_each_disguise_is_found_under_its_category(self):
        for label, (name, category) in DISGUISED.items():
            with self.subTest(label, name=name):
                offense = find_offense(name)

                self.assertIsNotNone(offense, name)
                self.assertEqual(offense.category, category)

    def test_a_common_name_goes_through(self):
        for name in COMMON:
            with self.subTest(name):
                self.assertIsNone(find_offense(name))

    def test_an_empty_name_has_nothing_to_find(self):
        self.assertIsNone(find_offense(""))
        self.assertIsNone(find_offense("   "))

    def test_the_offense_names_the_term_that_was_found(self):
        offense = find_offense("AdolfHitler99")

        self.assertEqual((offense.category, offense.term), ("nazism", "hitler"))

    def test_the_numeric_codes_are_a_whole_word_only(self):
        for code in NUMERIC_CODES:
            with self.subTest(code):
                self.assertIsNotNone(find_offense(code))
                self.assertIsNotNone(find_offense(f"Time {code}"))
                self.assertIsNone(find_offense(f"Time{code}x"))
                self.assertIsNone(find_offense(f"x{code}"))

    def test_a_word_is_as_long_as_the_term_was_written(self):
        """Squeezing letters must not turn the country into the slur"""
        self.assertIsNone(find_offense("Niger"))
        self.assertIsNotNone(find_offense("Nigger"))

    def test_every_listed_term_is_found_in_its_own_name(self):
        """A term nobody can find is a typo in the list"""
        for category, terms in CATEGORIES.items():
            for term in terms:
                with self.subTest(category=category, term=term):
                    self.assertIsNotNone(find_offense(term), term)

    def test_no_listed_term_is_a_common_name_of_the_list_above(self):
        for terms in CATEGORIES.values():
            for term in terms:
                with self.subTest(term):
                    self.assertNotIn(term.title(), COMMON)

    def test_the_terms_that_count_inside_a_word_are_listed_in_a_category(self):
        for term, category in CONTAINED_TERMS.items():
            with self.subTest(term):
                self.assertIn(category, CATEGORIES)

    def test_a_term_inside_a_word_repeats_only_its_own_letters(self):
        """The pattern of a contained term, letter by letter: not the word without repeats"""
        self.assertIsNotNone(find_offense("xXniiiggerXx"))
        self.assertIsNone(find_offense("Hannigan"))
        self.assertIsNone(find_offense("Nigeria"))

    def test_ordinary_names_with_marks_and_numbers_go_through(self):
        for name in ("Copa 2025!", "Loja 1 e 2", "Pinto | Cunha", "Noite 1!1!"):
            with self.subTest(name):
                self.assertIsNone(find_offense(name))

    def test_a_name_with_a_tab_or_a_break_between_words_keeps_the_words_apart(self):
        """A control that is a space is a separator, not hidden text: it must not join two words"""
        self.assertIsNone(find_offense("A\tFDPX"))
        self.assertIsNotNone(find_offense("Time\nFDP"))

    def test_the_patterns_of_the_contained_terms_begin_with_a_look_behind(self):
        """Without it a long run of one letter is tried again from each of its letters"""
        for pattern, _, term, *_ in CONTAINED:
            with self.subTest(term):
                self.assertTrue(pattern.pattern.startswith("(?<!"), pattern.pattern)

    def test_a_long_run_of_marks_is_cut_to_six_characters(self):
        for text, expected in (
            ("pedof" + "!" * 245 + "o", "pedof" + "!" * 6 + "o"),
            ("he" + "!" * 20, "he" + "!" * 6),
            ("he" + "1" * 20, "he111111"),
            ("a" + "1" * 6 + "b", "a" + "1" * 6 + "b"),
            ("a" + "1" * 7 + "b", "a111111b"),
            ("a" + "|" * 7 + "b", "a||||!|b"),
            ("a" + "1111" + "|" + "11" + "b", "a1111!1b"),
            ("a" + "1" * 4 + "!" + "1" * 4 + "b", "a1111!1b"),
        ):
            with self.subTest(text=text[:20]):
                self.assertEqual(cut_long_runs(text), expected)

    def test_what_a_term_needs_of_a_run_survives_the_cut(self):
        """The cut keeps how the run begins, a mark in the middle and how it ends"""
        for name in (
            "pedof" + "1!" * 122 + "o",
            "pedof" + "!1|" * 82 + "o",
            "he" + "!" * 248,
            "Oi! Oi! Oi! Oi! n1gger",
            "n" + "1" * 50 + "gger",
        ):
            with self.subTest(name=name[:24]):
                self.assertIsNotNone(find_offense(name))

    def test_a_name_made_to_be_slow_is_answered_at_once(self):
        """A coarse net on the time; the cost itself is fixed by the tests above"""
        slow = {
            "run then n": "!!!!!!" + "n" * 240,
            "run then h": "!!!!!!" + "h" * 120,
            "g around a run": "g" * 100 + "!!!!!!" + "g" * 140,
            "words with marks": "Fala! Oi! " * 25,
            "n and marks": "n!" * 120,
            "i and marks": "i!" * 120,
            "all three marks": "!1|" * 83,
            "only marks": "!" * 250,
            "term and a run of marks": "pedof" + "!1|" * 82,
            "term and a run of ones and marks": "pedof" + "1!" * 122,
            "mixed": "h!1|n g" * 36,
        }

        for label, name in slow.items():
            with self.subTest(label):
                best = min(cpu_times(lambda name=name: find_offense(name), repeat=5))

                self.assertLess(best, 0.2)

    def test_sixteen_slow_names_in_a_row_take_less_than_a_second(self):
        """Sums the time of sixteen names; it does not claim to measure parallel work"""

        def sixteen():
            threads = [
                threading.Thread(daemon=True, target=find_offense, args=("!1|" * 83,))
                for _ in range(16)
            ]

            for thread in threads:
                thread.start()

            for thread in threads:
                thread.join(timeout=20)
                self.assertFalse(thread.is_alive())

        self.assertLess(min(cpu_times(sixteen, repeat=3)), 1.0)

    def test_a_character_that_grows_in_nfkd_is_nothing_or_a_space_and_the_text_does_not_grow(self):
        """U+FDFA becomes 18 characters in NFKD: a name of 255 of them would be a text of 4,600
        to search, and no term is written with one. No clock here, the size is the proof."""
        self.assertEqual(_fold("a\ufdfab"), "ab")
        self.assertEqual(_fold("a\ufdfab", spaced=True), "a b")

        for char in (
            "\ufdfa",
            "\ufdfb",
            "\u33a8",
            "\u3213",
            "\u2167",
            "\u215a",
            "\u3231",
            "\ud55c",
        ):
            with self.subTest(char=ascii(char)):
                # U+215A is "5", a fraction slash and "6" in NFKD: the slash is a space
                self.assertLessEqual(len(_fold(char * 255)), 3 * 255)
                self.assertLessEqual(len(_fold(char * 255, spaced=True)), 3 * 255)
                self.assertLessEqual(max(len(text) for text in _texts(_fold(char * 255))), 4 * 255)

    def test_a_run_of_characters_no_pattern_reads_is_one_space(self):
        self.assertEqual(_fold("\ud55c" * 255), " ")
        self.assertEqual(_fold("a\uae40\ubbfc\uc900b"), "a b")

    def test_an_accent_is_taken_apart_and_a_full_width_letter_is_plain(self):
        self.assertEqual(_fold("Jos\u00e9 \u00d1and\u00fa Maric\u00e1"), "jose nandu marica")
        self.assertEqual(_fold("\uff28\uff29"), "hi")

    def test_a_capital_that_nfkd_makes_is_folded_again(self):
        """For every code point that has an ASCII capital in its NFKD, no capital comes out"""
        capitals = [
            char
            for char in map(chr, range(0x80, 0x110000))
            if any("A" <= part <= "Z" for part in unicodedata.normalize("NFKD", char))
        ]

        self.assertGreater(len(capitals), 400)
        self.assertEqual(
            _fold("\U0001d4d7\U0001d4f2\U0001d4fd\U0001d4f5\U0001d4ee\U0001d4fb"), "hitler"
        )

        for char in capitals:
            self.assertFalse(any("A" <= part <= "Z" for part in _fold(char)), ascii(char))

    def test_the_cut_of_the_runs_is_made_on_every_text(self):
        """A text that skipped the cut would cost a time that grows with the square of the run"""
        with patch.object(offensive_names, "cut_long_runs", wraps=cut_long_runs) as spy:
            texts = _texts(_fold("p e d o f " + "!1|" * 82))

        # one call for each of the six readings of the name, before the equal ones are dropped
        self.assertEqual(spy.call_count, 6)
        self.assertTrue(texts)

        for text in texts:
            self.assertNotIn("!1|!1|!1|", text)

    def test_hei_and_digits_pass_in_a_text_too_but_the_hate_numbers_do_not(self):
        """In a text the numbers that are a code do not count, but the digits of "Hei1881" are the
        disguise of "heil" there as they are in a name"""
        for text in ("Hei123 is a name", "Rua Hei2024, 100", "Hei88 is a round", "Hei14 here"):
            with self.subTest(text):
                self.assertIsNone(find_offense_in_text(text))

        for text in ("Hei1881 is a name", "a Hei123 and a Hei1l", "Hei18 here"):
            with self.subTest(text):
                self.assertIsNotNone(find_offense_in_text(text))

    def test_the_words_that_pass_by_decision_pass_alone_and_one_by_one(self):
        self.assertEqual(ALLOWED_WORDS, {"fodder", "he11", "he!!", "he||", "hei!", "hei1"})

        for word in ALLOWED_WORDS:
            with self.subTest(word):
                self.assertIsNone(find_offense(word))
                self.assertIsNone(find_offense(word.upper()))
                self.assertIsNone(find_offense(f"Time {word} Cup"))

    def test_a_ligature_name_with_an_invisible_pass_reads_both_ways(self):
        """The ligature is nothing in one reading and a space in the other"""
        self.assertIsNotNone(find_offense("Hi\ufdfatler"))
        self.assertIsNotNone(find_offense("Maria\ufdfaPuta"))
        self.assertIsNone(find_offense("\u0645\u062d\u0645\u062f \ufdfa"))

    def test_a_soft_hyphen_in_a_word_does_not_make_it_a_term(self):
        self.assertIsNone(find_offense("Com\u00adputa\u00addor"))
        self.assertIsNone(find_offense("Jos\u00e9\u2028Silva"))


class TestOffensiveText(TestCase):
    """The same filter for the texts that are long: windows, and numbers that are only numbers"""

    def test_a_term_is_found_wherever_it_stands_in_a_long_text(self):
        """The text is read whole: a separator of any kind, or none, around the term"""
        for separator in (" ", ",", "\n", "", ".", "\t"):
            filler = ("palavra" + separator) * 200

            for position in range(0, 900, 41):
                text = (filler[:position] + " hitler " + filler)[:1000]

                with self.subTest(separator=ascii(separator), position=position):
                    self.assertIsNotNone(find_offense_in_text(text))

    def test_a_term_with_a_wide_gap_between_its_letters_is_found_wherever_it_stands(self):
        """The gap of the hacker: letters far apart, in the middle of 1000 characters"""
        fill = "abc de " * 60

        for term in ("hitler", "viado", "puta", "nigger"):
            for unit in (" ", ".", "-", "!", "2", "_"):
                for gap in (3, 9, 15, 30):
                    for position in (0, 100, 200, 245, 251, 300):
                        spaced = (unit * gap).join(term)
                        text = (fill[:position] + " " + spaced + " " + "fg hi " * 100)[:1000]

                        with self.subTest(term=term, unit=unit, gap=gap, position=position):
                            self.assertIsNotNone(find_offense_in_text(text))

    def test_a_term_stuck_to_long_words_on_both_sides_is_found(self):
        self.assertIsNotNone(find_offense_in_text("a" * 251 + "hitler" + "b" * 40))
        self.assertIsNotNone(find_offense_in_text("a" * 251 + " h i t l e r " + "b" * 40))
        self.assertIsNotNone(find_offense_in_text("a" * 251 + ",H.i t l e r," + "b" * 40))

    def test_a_word_next_to_a_name_is_not_cut_in_two(self):
        """There are no windows: Fagundes in any place is Fagundes"""
        names = ("Maria Silva, " * 40)[:251] + "Fagundes, " + ("Ana Paula, " * 30)

        self.assertEqual(names.index("Fagundes"), 251)
        self.assertIsNone(find_offense_in_text(names))
        self.assertIsNone(find_offense_in_text("Fagundes " * 100))

    def test_a_text_past_the_most_that_is_searched_is_a_mistake_and_is_not_read(self):
        self.assertEqual(MAX_SEARCHED, 2000)
        self.assertIsNone(find_offense("a" * MAX_SEARCHED))

        for text in ("a " * 1_400_000, "a" * 1_000_000, "a" * (MAX_SEARCHED + 1)):
            # Refused before any work is done: no clock, the filter itself is not called
            with patch.object(offensive_names, "_find", side_effect=AssertionError("read it")):
                with self.assertRaises(ValueError):
                    find_offense(text)

                with self.assertRaises(ValueError):
                    find_offense_in_text(text)

    def test_gluing_a_very_long_run_of_short_words_takes_a_time_that_grows_with_its_size(self):
        text = "a " * 400_000

        best = min(cpu_times(lambda: _glue(text, text), repeat=3))

        # The GitHub runner took 1.005 s; a quadratic glue at this size takes minutes.
        self.assertLess(best, 3.0)

    def test_the_numbers_that_are_a_code_in_a_name_are_only_numbers_in_a_text(self):
        for text in ("Rua Pedro II, 1488", "R$ 14,88", "14 88", "Rodada 88", "1488"):
            with self.subTest(text):
                self.assertIsNone(find_offense_in_text(text))
                if "1488" in text or "14 88" in text or "14,88" in text:
                    self.assertIsNotNone(find_offense(text))

        self.assertIsNotNone(find_offense("1488"))
        self.assertIsNotNone(find_offense("14 88"))

    def test_the_words_still_count_next_to_the_numbers(self):
        self.assertIsNotNone(find_offense_in_text("Heil Hitler white power 1488"))
        self.assertIsNotNone(find_offense_in_text("Rua Hitler, 1488"))

    def test_a_paragraph_break_is_a_space_and_does_not_glue_the_words(self):
        self.assertIsNone(find_offense_in_text("Ass\nunto\tsilva"))
        self.assertIsNotNone(find_offense_in_text("Boa noite\nPuta\nque pariu"))

    def test_ordinary_sentences_about_a_tournament_and_a_store_are_taken(self):
        sentences = (
            "Torneio de Pok\u00e9mon TCG, inscri\u00e7\u00e3o R$ 20, premia\u00e7\u00e3o em "
            "booster",
            "Inscri\u00e7\u00f5es at\u00e9 sexta-feira \u00e0s 18h. Vagas limitadas a 32 "
            "jogadores.",
            "Loja especializada em card games: Magic, Yu-Gi-Oh!, Pok\u00e9mon e Lorcana",
            "Aberto de segunda a s\u00e1bado, das 10h \u00e0s 19h, aos domingos s\u00f3 com "
            "torneio",
            "Rua Pedro II, 1488, sala 2 - Centro",
            "Av. Assis Brasil, 88, loja 14",
            "Pr\u00eamio: 1\u00ba lugar booster box, 2\u00ba lugar 6 boosters, 3\u00ba e 4\u00ba "
            "um deck pronto",
            "Formato Standard. Trazer deck de 60 cartas, sideboard de 15 e documento com foto",
            "Taxa de R$ 14,88 por jogador, pagamento no balc\u00e3o ou por PIX",
            "Passo Fundo, Cassino, Nova Prata, Santa Maria, Bag\u00e9",
            "Casa do Pinto, rua Cuca Fresca, esquina com a Bocage",
            "Fodder do Magic \u00e9 uma criatura barata; Hell \u00e9 inferno em ingl\u00eas",
        )

        for text in sentences:
            with self.subTest(text):
                self.assertIsNone(find_offense_in_text(text))


class TestRealNamesAStricterReadingWouldRefuse(TestCase):
    """Names and texts that pass today and that a stricter filter would refuse: each one is the
    name of the case that fixes the stricter reading out, in the places where the reading ends"""

    def test_a_one_that_closes_the_name_is_a_number_and_a_one_before_a_letter_is_part_of_a_word(
        self,
    ):
        for name in ("Puta1nha", "Shit1ngton", "Lesbo1de", "Puta11x", "nazist111111111a"):
            with self.subTest(name):
                self.assertIsNone(find_offense(name))

        for name in ("Puta1", "Puta11"):
            with self.subTest(name):
                self.assertIsNotNone(find_offense(name))

    def test_a_tab_between_two_letters_of_a_name_is_a_space_not_a_removed_character(self):
        self.assertIsNone(find_offense("adolfh\titler"))
        self.assertIsNotNone(find_offense("adolfhitl\x08er"))

    def test_a_name_with_a_spacing_mark_of_another_script_is_not_read_through_the_mark(self):
        """A mark like the visarga (Mc) prints as a sign: it does not hide a term as U+034F does"""
        for name in ("adolfh\u0903itler", "arrom\u0903bado", "arro\u0903mbado"):
            with self.subTest(ascii(name)):
                self.assertIsNone(find_offense(name))

    def test_pieces_that_only_spell_a_term_with_letters_that_are_digits_are_not_glued(self):
        """A piece is made of letters (`isalpha`): a digit that stands for a letter is not one"""
        for name in ("v1a dinho", "Time s1e gheil", "ca ra1ho", "p1r oca", "Time ba1 tola"):
            with self.subTest(name):
                self.assertIsNone(find_offense(name))

    def test_a_loose_letter_needs_a_word_around_it_to_count_as_loose(self):
        for name in ("kill 1!1!all gays", "foda s1!1!1!e", "Oi! h e i |!", "preta!1|!1|! imunda"):
            with self.subTest(name):
                self.assertIsNone(find_offense(name))

    def test_two_strays_at_each_end_are_read_and_three_are_not(self):
        self.assertIsNotNone(find_offense("A B p u t a Z W"))
        self.assertIsNone(find_offense("Time A z y k l o n b X Y"))

    def test_the_words_of_a_term_need_a_separator_between_them(self):
        self.assertIsNone(find_offense("kebabremo\uffa0ver"))
        self.assertIsNone(find_offense("lesbo\u215aAna"))


class TestPiecesOfThreeLetters(TestCase):
    """A piece is a word of up to three letters, and exactly three is still a piece"""

    def test_pieces_of_exactly_three_letters_are_glued(self):
        for name in (
            "whi_tepower",
            "ass_hole",
            "Time bul.lshit",
            "pu.tin.ha",
            "sie gh eil",
            "goe.bbe.ls",
        ):
            with self.subTest(name):
                self.assertIsNotNone(find_offense(name))

    def test_a_piece_of_four_letters_is_not_one(self):
        self.assertIsNone(find_offense("Fran ces"))
        self.assertEqual(_glue("fran ces", "fran ces"), "fran ces")

    def test_a_loose_run_of_marks_between_letters_is_not_read_as_letters_of_a_word_that_passes(
        self,
    ):
        self.assertIsNone(find_offense("k_i_l_!_j_e_w_s"))

    def test_a_private_use_character_and_a_code_point_with_no_meaning_are_not_hidden_in_a_name(
        self,
    ):
        from application.domain.moderation.invisible_characters import (  # pylint: disable=C0415
            has_hidden_character,
        )

        self.assertFalse(has_hidden_character("Ana\ue000X"))
        self.assertFalse(has_hidden_character("Ana\u0378X"))
        self.assertTrue(has_hidden_character("Ana\uffffX"))


class TestPairsOfLetters(TestCase):
    """The pre-filter by neighbour letters: it may skip a pattern, never one that would match"""

    def test_the_pairs_of_a_term_are_its_neighbour_letters_with_the_marks_an_i_and_an_l_can_be(
        self,
    ):
        self.assertEqual(_pairs("puta"), (frozenset({"pu"}), frozenset({"ut"}), frozenset({"ta"})))

        heil = _pairs("heil")

        self.assertEqual(heil[0], frozenset({"he"}))
        self.assertEqual(heil[1], frozenset({"ei", "e1", "e!", "e|"}))
        self.assertEqual(len(heil[2]), 16)
        self.assertIn("1|", heil[2])
        self.assertIn("il", heil[2])

    def test_the_words_of_a_term_have_no_pair_between_them(self):
        self.assertEqual(_pairs("fdp a"), (frozenset({"fd"}), frozenset({"dp"})))

    def test_every_term_has_all_its_pairs_in_itself_and_in_its_disguises(self):
        """The pre-filter is a necessary condition: it holds for the term and for its spellings"""
        for patterns in (offensive_names.CONTAINED, offensive_names.WHOLE):
            for _, _, term, _, pairs in patterns:
                for spelling in (
                    term,
                    term.replace("i", "1"),
                    term.replace("l", "!"),
                    term.replace("i", "|").replace("l", "1"),
                ):
                    text = spelling.translate(offensive_names.LOOK_ALIKES)
                    neighbours = {text[at : at + 2] for at in range(len(text) - 1)}

                    with self.subTest(term=term, spelling=spelling):
                        for pair in pairs:
                            self.assertFalse(pair.isdisjoint(neighbours), (spelling, sorted(pair)))

    def test_a_pattern_runs_only_when_the_text_has_all_the_pairs_of_its_term(self):
        """Spy on the pattern: "aqua" needs aq, qu and ua side by side, not just a, q, u"""
        for text, runs in (
            ("zebra quatro", False),
            ("zebraquatro", True),
            ("aquarium", True),
            ("aqueduto auto", False),
        ):
            pattern = MagicMock()
            pattern.finditer.return_value = iter(())
            entry = (pattern, "profanity", "aqua", frozenset("aqu"), _pairs("aqua"))

            with patch.object(offensive_names, "CONTAINED", []):
                with patch.object(offensive_names, "WHOLE", [entry]):
                    find_offense(text)

            with self.subTest(text):
                self.assertEqual(pattern.finditer.called, runs)


class TestGluedPieces(TestCase):
    """The pieces glued back together: what is a piece and what is a phrase"""

    def test_a_digit_or_a_sign_that_stands_alone_is_not_a_piece(self):
        for name in (
            "5 hit",
            "Time 5 Pic",
            "Sala 7 Wat",
            "Shi 7",
            "Chen Shi 77",
            "Wang Shi 7",
            "Fotos: 5 pics",
            "Hei1",
        ):
            with self.subTest(name):
                self.assertIsNone(find_offense(name))

    def test_a_digit_that_is_a_letter_inside_a_short_word_is_still_a_piece(self):
        """The word "t4" is "ta" with the 4 read as an a: the digit has a letter around it"""
        for name in ("pu t4", "sh i7", "t w4t", "f 4g", "go 0k", "les b0", "pe d0 fi lo"):
            with self.subTest(name):
                self.assertIsNotNone(find_offense(name), name)

        self.assertEqual(_glue("pu ta", "pu t4"), "puta")
        self.assertEqual(_glue("pe do fi lo", "pe d0 fi lo"), "pedofilo")
        # a word typed with no letter at all is not a piece, whatever it is read as
        self.assertEqual(_glue("pu ta", "pu 74"), "pu ta")

    def test_real_phrases_of_two_short_words_are_not_joined(self):
        self.assertEqual(UNJOINED_PHRASES, {("via", "do")})

        for name in (
            "Avenida Via do Contorno, 100",
            "Via do Porto",
            "pela via do di\u00e1logo",
            "Trof\u00e9u pela via do campe\u00e3o",
        ):
            with self.subTest(name):
                self.assertIsNone(find_offense_in_text(name))
                self.assertIsNone(find_offense(name))

    def test_the_same_phrase_without_the_space_or_spelled_out_still_falls(self):
        for name in ("Viado", "Via d o", "V i a d o", "viado1"):
            with self.subTest(name):
                self.assertIsNotNone(find_offense(name), name)

    def test_the_phrase_with_a_dot_or_a_dash_is_the_price_of_the_exception(self):
        """Decided with the owner of the list: the exact phrase is not joined, however spaced"""
        for name in ("Via.do", "Via-do", "Via_do", "VIA DO", "via do"):
            with self.subTest(name):
                self.assertIsNone(find_offense(name))

    def test_the_glue_is_the_same_for_a_piece_that_is_still_short_in_the_second_pass(self):
        """The second pass joins a piece still short to the next word; the phrase holds there too"""
        self.assertEqual(_glue("via do", "via do"), "via do")
        self.assertEqual(_glue("hit ler", "hit ler"), "hitler")
        self.assertEqual(_glue("pe do fi lo", "pe do fi lo"), "pedofilo")
        self.assertEqual(_glue("time pu ta", "time pu ta"), "time puta")
        self.assertEqual(_glue("5 hit", "5 hit"), "5 hit")
        self.assertEqual(_glue("s hit", "5 hit"), "s hit")


class TestSignsThatSpellLetters(TestCase):
    """A sign the NFKD turns into letters is a word of its own, not the end of the word before"""

    def test_a_term_followed_by_a_sign_that_spells_letters_falls(self):
        for sign in ("\u2122", "\u2120", "\u2116", "\u338f", "\u339c", "\u33c4", "\u33c3"):
            with self.subTest(sign=ascii(sign)):
                self.assertIsNotNone(find_offense("Puta" + sign))
                self.assertIsNotNone(find_offense("Cunt" + sign))

    def test_a_square_letter_of_one_character_is_still_a_letter(self):
        self.assertIsNotNone(
            find_offense("\U0001f137\U0001f138\U0001f143\U0001f13b\U0001f134\U0001f141")
        )
        self.assertIsNone(find_offense("Cunt\U0001f132"[:0] or "Maria\U0001f132"))


class TestLocateOffense(TestCase):
    """Where in a long text the term is, for the screen to show it"""

    FILLER = "palavra de teste " * 80

    def _text(self, position, size, term=" puta "):
        return (self.FILLER[:position] + term + self.FILLER)[:size]

    def test_the_constants(self):
        longest = max(
            len(term)
            for terms in (*CATEGORIES.values(), CONTAINED_TERMS)
            for term in terms
            if term.isascii()
        )

        self.assertEqual(LOCATE_CHUNKS, 16)
        self.assertEqual(LOCATE_EXTEND, 20)
        self.assertEqual(LOCATE_LEAD, 2 * longest)
        self.assertEqual(LOCATE_LEAD, 46)

    def test_the_default_budget_is_sixty_milliseconds(self):
        self.assertEqual(LOCATE_BUDGET, 0.06)
        self.assertEqual(inspect.signature(locate_offense).parameters["budget"].default, 0.06)

    def test_the_piece_with_the_term_is_short_and_has_the_term(self):
        text = self._text(500, 800, " hitler ")
        found = locate_offense(text, budget=60)

        self.assertIn("hitler", found["excerpt"])
        self.assertLessEqual(len(found["excerpt"]), LOCATE_LEAD + 50 + LOCATE_EXTEND)
        self.assertEqual(text[found["end"] - 10 : found["end"]], found["excerpt"][-10:])

    def test_the_place_is_exactly_this_for_three_texts(self):
        """A step of another size, or a cut of another kind, moves these numbers"""
        text = self._text(400, 800, " hitler ")
        self.assertEqual(
            locate_offense(text, budget=60),
            {
                "excerpt": (
                    "te palavra de teste palavra de teste palavra d hitler "
                    "palavra de teste palavra de teste palavra de"
                ),
                "end": 452,
            },
        )

        text = self._text(513, 1000)
        self.assertEqual(
            locate_offense(text, budget=60),
            {
                "excerpt": (
                    " palavra de teste palavra de teste palavra de teste pal puta "
                    "palavra de teste palavra de teste palavra de teste"
                ),
                "end": 569,
            },
        )

        text = self._text(41, 100)
        self.assertEqual(
            locate_offense(text, budget=60),
            {"excerpt": "palavra de teste palavra de teste palavra puta", "end": 46},
        )

    def test_a_cut_falls_on_a_line_break_or_a_tab_as_it_falls_on_a_space(self):
        """Words separated by line breaks (or tabs): the piece ends at one of them, never in the
        middle of a word"""
        for separator in ("\n", "\t"):
            filler = ("palavra" + separator + "de" + separator + "teste" + separator) * 80
            text = (filler[:400] + separator + "puta" + separator + filler)[:801]

            with self.subTest(ascii(separator)):
                found = locate_offense(text, budget=60)

                self.assertEqual(found["end"], 413)
                self.assertEqual(text[found["end"]], separator)
                self.assertIn("puta", found["excerpt"])
                self.assertIsNotNone(find_offense_in_text(found["excerpt"]))

    def test_the_term_in_any_place_of_a_text_of_a_thousand_characters(self):
        for position in range(0, 900, 53):
            text = self._text(position, 1000)

            with self.subTest(position=position):
                found = locate_offense(text, budget=60)

                self.assertIsNotNone(found)
                self.assertLessEqual(len(found["excerpt"]), LOCATE_LEAD + 63 + LOCATE_EXTEND)
                self.assertGreater(found["end"], position)
                self.assertLessEqual(found["end"] - len(found["excerpt"]), position + 1)
                self.assertLessEqual(found["end"], len(text))
                # what is shown is refused by itself
                self.assertIsNotNone(find_offense_in_text(found["excerpt"]))

    def test_the_end_is_never_past_the_text(self):
        for size in (100, 1000):
            for position in range(0, size - 10, 7):
                text = self._text(position, size)

                if find_offense_in_text(text):
                    with self.subTest(size=size, position=position):
                        self.assertLessEqual(locate_offense(text, budget=60)["end"], size)

    def test_a_term_that_ends_exactly_where_a_piece_ends_is_in_that_piece(self):
        size = 160
        step = size // LOCATE_CHUNKS

        for piece in range(1, LOCATE_CHUNKS):
            end = piece * step
            text = ("x" * (end - 5) + " puta" + " " + "x" * size)[:size]

            with self.subTest(piece=piece):
                self.assertEqual(text[end - 4 : end], "puta")
                found = locate_offense(text, budget=60)

                self.assertIn("puta", found["excerpt"])
                self.assertLessEqual(found["end"] - len(found["excerpt"]), end - 4)

    def test_a_beginning_of_the_text_never_ends_in_the_middle_of_a_word(self):
        text = self._text(500, 800, " hitler ")
        seen = []
        real = offensive_names.find_offense_in_text

        def spy(part):
            seen.append(part)

            return real(part)

        with patch.object(offensive_names, "find_offense_in_text", spy):
            locate_offense(text, budget=60)

        self.assertGreater(len(seen), 2)

        for part in seen[:-1]:
            at = len(part)
            self.assertTrue(
                at == len(text)
                or text[at].isspace()
                or not any(c.isspace() for c in text[at : at + LOCATE_EXTEND]),
                part[-12:],
            )

    def test_a_cut_without_a_blank_near_it_falls_where_it_is(self):
        text = "x" * 100 + " hitler " + "y" * 100
        found = locate_offense(text, budget=60)

        self.assertIn("hitler", found["excerpt"])

    def test_the_piece_is_checked_before_it_is_given(self):
        """A text the filter refuses only as a whole, not in the piece, has no answer"""
        text = "x" * 160

        with patch.object(offensive_names, "find_offense_in_text", lambda part: len(part) >= 100):
            self.assertIsNone(locate_offense(text, budget=60))

    def test_a_clean_text_whose_size_is_a_whole_number_of_steps_has_no_place(self):
        """The last 46 characters, cut where a word starts, are an offense alone; the text is not"""
        text = "b" * 18 + "puta " + "c" * 41

        self.assertEqual(len(text), 64)
        self.assertIsNone(find_offense_in_text(text))
        self.assertIsNotNone(find_offense_in_text(text[-LOCATE_LEAD:]))
        self.assertIsNone(locate_offense(text, budget=60))

    def test_the_end_of_the_budget_is_not_the_budget_itself(self):
        """The clock that says exactly the budget has not run over it"""
        text = self._text(300, 800, " puta ")
        ticks = itertools.chain([0.0], itertools.repeat(0.06))

        self.assertIsNotNone(locate_offense(text, budget=0.06, clock=lambda: next(ticks)))

    def test_the_budget_is_looked_at_again_before_the_piece_is_checked(self):
        text = self._text(300, 800, " puta ")
        # the start and the four looks of the loop are inside the budget, the last look is not
        calls = itertools.count()

        def clock():
            return 0.0 if next(calls) < 5 else 5.0

        self.assertIsNone(locate_offense(text, budget=0.06, clock=clock))

    def test_without_the_budget_there_is_no_answer(self):
        text = ("palavra de teste " * 30) + " puta " + ("palavra " * 30)
        ticks = iter([0.0, 5.0, 5.0, 5.0, 5.0, 5.0, 5.0])

        self.assertIsNone(locate_offense(text, budget=0.06, clock=lambda: next(ticks)))

    def test_a_clean_text_has_no_place_whatever_its_size(self):
        self.assertIsNone(locate_offense("Torneio aberto a todos os jogadores", budget=60))
        self.assertIsNone(locate_offense("", budget=60))

        for size in (16, 32, 48, 1024):
            with self.subTest(size=size):
                self.assertIsNone(locate_offense("a " * (size // 2), budget=60))

    def test_a_short_text_has_a_step_of_one(self):
        self.assertEqual(locate_offense("puta", budget=60), {"excerpt": "puta", "end": 4})

    def test_the_term_spelled_letter_by_letter_that_starts_in_the_piece_before_is_shown(self):
        longest = max(
            (
                term
                for terms in CATEGORIES.values()
                for term in terms
                if term.isascii() and " " not in term
            ),
            key=len,
        )
        spelled = " ".join(longest)

        for position in range(0, 400, 37):
            text = self._text(position, 900, " " + spelled + " ")

            with self.subTest(position=position):
                found = locate_offense(text, budget=60)

                self.assertIsNotNone(found)
                self.assertIsNotNone(find_offense_in_text(found["excerpt"]))

    def test_the_case_of_a_name_in_a_bio(self):
        self.assertEqual(
            locate_offense("Resultado: Go Ok venceu a final", budget=60),
            {"excerpt": "Resultado: Go Ok", "end": 16},
        )


class TestMistakesTheBatteryFound(TestCase):
    """One test for each hole of the mutation battery of the 7th round that is not in the groups"""

    def test_the_letters_of_the_other_alphabets_that_spell_a_z_are_read(self):
        """The negative circled, the negative squared and the regional letters are in the table of
        look-alikes, not in the NFKD, and the z is a letter of it"""
        for base in (0x1F150, 0x1F170, 0x1F1E6):
            name = "".join(chr(base + ord(letter) - ord("a")) for letter in "nazi")

            with self.subTest(base=hex(base)):
                self.assertEqual(find_offense(name).term, "nazi")

    def test_a_private_use_character_is_read_as_a_space_and_does_not_join_the_letters(self):
        """Decided: it prints as a box, so it separates the words and does not hide a term"""
        self.assertIsNone(find_offense("arro\ue000mbada"))
        self.assertEqual(find_offense("arro\ue000mbada"), find_offense("arro mbada"))
        # a space between whole words is how a private use character is read
        self.assertIsNotNone(find_offense("Time Hitler\ue000Oficial"))

    def test_the_term_that_is_told_is_the_longest_when_marks_stand_for_letters(self):
        """The text that reads the marks (1, !, |) as letters reports the term it found in it"""
        for name in ("p u t a r 1 a", "p.u.t.a.r.1.a", "p-u-t-a-r-1-a", "p_u_t_a_r_1_a"):
            with self.subTest(name):
                self.assertEqual(find_offense(name).term, "putaria")


class TestSignsInTheMiddleOfATerm(TestCase):
    """A sign that spells letters (SQUARE IN, SQUARE PH) is a word of its own at the end of a name
    and part of the word in the middle of a term"""

    MIDDLE = (
        ("b\u33ccladen", "binladen"),
        ("estu\u33daador", "estuprador"),
        ("pedo\u33d7ile", "pedophile"),
        ("neo\u3381zi", "neonazi"),
        ("dac\u33cau", "dachau"),
        ("fo\u3372se", "fodase"),
    )

    def test_a_sign_in_the_middle_of_a_term_is_the_letters_of_the_term(self):
        for name, term in self.MIDDLE:
            with self.subTest(name=ascii(name)):
                self.assertEqual(find_offense(name).term, term)

    def test_a_sign_at_the_end_is_a_word_of_its_own(self):
        self.assertEqual(find_offense("Puta\u2122").term, "puta")
        self.assertEqual(_fold("puta\u2122", spaced=True).split(), ["puta", "tm"])
        self.assertEqual(_fold("puta\u2122", spaced=False), "putatm")

    def test_the_two_readings_of_a_sign(self):
        self.assertEqual(_decompose("\u33cc", spaced=True), " in ")
        self.assertEqual(_decompose("\u33cc", spaced=False), "in")
        self.assertEqual(_decompose("a", spaced=True), "a")
        self.assertEqual(_decompose("\ufdfa", spaced=True), " ")
        self.assertEqual(_decompose("\ufdfa", spaced=False), "")

    def test_what_spells_letters(self):
        for sign in ("\u2122", "\u33cc", "\u2116", "\u338f"):
            with self.subTest(sign=ascii(sign)):
                self.assertTrue(spells_letters(sign))

        for char in ("a", "\u00e9", "\ufdfa", "\u00bd", "\ufb01", "x"):
            with self.subTest(char=ascii(char)):
                self.assertFalse(spells_letters(char), unicodedata.name(char))

    def test_the_second_reading_runs_only_with_a_sign_that_spells_letters(self):
        with patch.object(offensive_names, "_find", wraps=_find) as find:
            find_offense("Maria Silva")
            self.assertEqual([call.kwargs["spaced"] for call in find.call_args_list], [False])

        with patch.object(offensive_names, "_find", wraps=_find) as find:
            find_offense("Maria\u2122 Silva")
            self.assertEqual([call.kwargs["spaced"] for call in find.call_args_list], [False, True])


class TestWhatDrawsOverOrSeparatesIsReadThrough(TestCase):
    """A sign that encloses a letter (Me) is read through like the other combining marks, a line or
    paragraph separator is read with and without the break, and a modifier letter is folded by
    the NFKD: none of them hides a term, in any place of it"""

    # One term of three of the categories, written in lower case.
    TERMS = {"nazism": "hitler", "profanity": "porra", "racism": "crioulo"}
    FILLER = "palavra de teste " * 20

    def _inserted(self, term, sign):
        """The term with the sign in every place of it, the ends included."""
        return [term[:at] + sign + term[at:] for at in range(len(term) + 1)]

    def _assert_found_in_every_place(self, sign):
        for category, term in self.TERMS.items():
            for name in self._inserted(term, sign):
                with self.subTest(category=category, name=ascii(name)):
                    self.assertEqual(find_offense(name).category, category)
                    self.assertEqual(find_offense(name).term, term)
                    inside = self.FILLER + name + " " + self.FILLER
                    self.assertIsNotNone(find_offense_in_text(inside))

    def test_the_examples_of_the_review_are_refused(self):
        for name in (
            "Hitl\u20dder",
            "Hitle\u20ddr",
            "Hi\u20ddtler",
            "H\u0488itler",
            "Hitl\u20dd\u20dder",
            "po\u20ddrra",
        ):
            with self.subTest(name=ascii(name)):
                self.assertIsNotNone(find_offense(name))
                self.assertIsNotNone(find_offense_in_text(self.FILLER + name + " " + self.FILLER))

    def test_an_enclosing_mark_is_read_through_in_every_place_of_a_term(self):
        self._assert_found_in_every_place("\u20dd")

    def test_every_enclosing_mark_there_is_is_read_through(self):
        enclosing = [
            chr(code)
            for code in range(0x110000)
            if unicodedata.category(chr(code)) == "Me"
        ]

        self.assertGreaterEqual(len(enclosing), 10)

        for sign in enclosing:
            with self.subTest(sign=ascii(sign)):
                self.assertEqual(find_offense("Hitl" + sign + "er").term, "hitler")

    def test_the_emoji_of_a_key_is_still_a_name(self):
        """The keycap is a digit, U+FE0F and an enclosing mark (U+20E3): it is not a term"""
        for name in ("Pedro 1\ufe0f\u20e3", "Pedro 1\u20e3", "1\ufe0f\u20e3 Time"):
            with self.subTest(name=ascii(name)):
                self.assertIsNone(find_offense(name))
                self.assertIsNone(find_offense_in_text(self.FILLER + name + " " + self.FILLER))

    def test_a_line_or_paragraph_separator_does_not_hide_a_term_in_any_place_of_it(self):
        for sign in ("\u2029", "\u2028"):
            self._assert_found_in_every_place(sign)

    def test_a_modifier_letter_is_folded_into_its_letter_in_any_place_of_a_term(self):
        """Lm is not dropped: the NFKD turns it into the letter it stands for"""
        forms = {}

        for code in range(0x110000):
            char = chr(code)
            folded = unicodedata.normalize("NFKD", char)

            if unicodedata.category(char) == "Lm" and len(folded) == 1 and folded.isascii():
                forms.setdefault(folded.lower(), char)

        for category, term in self.TERMS.items():
            replaced = 0

            for at, letter in enumerate(term):
                if letter in forms:
                    replaced += 1
                    name = term[:at] + forms[letter] + term[at + 1 :]

                    with self.subTest(category=category, name=ascii(name)):
                        self.assertEqual(find_offense(name).term, term)

            self.assertGreaterEqual(replaced, 3, term)

    def test_the_examples_of_a_modifier_letter(self):
        self.assertEqual(find_offense("\u02b0itler").term, "hitler")
        self.assertEqual(find_offense("n\u1d43zi").term, "nazi")
