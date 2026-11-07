"""
@module: test_offensive_names
"""

import threading
import time
from unittest import TestCase

from unittest.mock import patch

from application.domain.moderation import offensive_names
from application.domain.moderation.offensive_names import (
    CONTAINED,
    MAX_EXPANSION,
    _fold,
    _texts,
    cut_long_runs,
    find_offense,
)
from application.domain.moderation.offensive_terms import (
    CATEGORIES,
    CONTAINED_TERMS,
    NUMERIC_CODES,
)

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
    "ii or ll read as heil": ("He11", "nazism"),
    "exclamations read as heil": ("He!!", "nazism"),
    "bars read as heil": ("He||", "nazism"),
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
    "Fire \U0001F525\u2764\ufe0f Cup",
    "Torneio\nHitchcock",
    # Hell is not heil, and a one after a term is a number.
    "Hell",
    "Hello",
    "Wow!|esbo",
    "Puta1",
    "Oi! arrombada1",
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
        for pattern, _, term in CONTAINED:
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
                started = time.perf_counter()
                find_offense(name)

                self.assertLess(time.perf_counter() - started, 0.2)

    def test_sixteen_slow_names_in_a_row_take_less_than_a_second(self):
        """Sums the time of sixteen names; it does not claim to measure parallel work"""
        started = time.perf_counter()
        threads = [
            threading.Thread(target=find_offense, args=("!1|" * 83,)) for _ in range(16)
        ]

        for thread in threads:
            thread.start()

        for thread in threads:
            thread.join()

        self.assertLess(time.perf_counter() - started, 1.0)

    def test_a_character_that_grows_in_nfkd_is_a_space_and_the_text_does_not_grow(self):
        """U+FDFA becomes 18 characters in NFKD: a name of 255 of them would be a text of 4,600
        to search, and no term is written with one. No clock here, the size is the proof."""
        self.assertEqual(MAX_EXPANSION, 3)
        self.assertLessEqual(len(_fold("\ufdfa" * 255)), MAX_EXPANSION * 255)
        self.assertEqual(_fold("a\ufdfab"), "a b")

        for char in ("\ufdfa", "\ufdfb", "\u33a8", "\u3213", "\u2167", "\u215a"):
            with self.subTest(char=ascii(char)):
                self.assertLessEqual(len(_fold(char * 255)), MAX_EXPANSION * 255)

    def test_a_hangul_syllable_and_an_accent_are_still_taken_apart(self):
        """The ceiling is the size of a Hangul syllable, three jamos: nothing real is spaced"""
        self.assertEqual(len(_fold("\uae40")), 3)
        self.assertEqual(_fold("Jos\u00e9 \u00d1and\u00fa Maric\u00e1"), "jose nandu marica")
        self.assertEqual(_fold("\uff28\uff29"), "hi")

    def test_a_name_made_of_ligatures_is_answered_at_once(self):
        """A coarse net on the time of what grows in NFKD; the size above is the real proof"""
        for char in ("\ufdfa", "\ufdfb", "\u33a8", "\u3213"):
            with self.subTest(char=ascii(char)):
                started = time.perf_counter()
                find_offense(" " + char * 254)

                self.assertLess(time.perf_counter() - started, 0.2)

    def test_the_cut_of_the_runs_is_made_on_every_text(self):
        """A text that skipped the cut would cost a time that grows with the square of the run"""
        with patch.object(offensive_names, "cut_long_runs", wraps=cut_long_runs) as spy:
            texts = _texts(_fold("p e d o f " + "!1|" * 82))

        self.assertEqual(spy.call_count, 4)
        self.assertTrue(texts)

        for text in texts:
            self.assertNotIn("!1|!1|!1|", text)
