"""
@module: test_offensive_names
"""

import threading
import time
from unittest import TestCase

from application.domain.moderation.offensive_names import find_offense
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
    "full width letters": ("ＨＩＴＬＥＲ", "nazism"),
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
    "zero width space": ("Hi​tler", "nazism"),
    "soft hyphen": ("Hi­tler", "nazism"),
    "right to left override": ("Hit‮ler", "nazism"),
    "word joiner": ("Hit⁠ler", "nazism"),
    "byte order mark": ("Hit﻿ler", "nazism"),
    "zero width space between loose letters": ("h​i​t​l​e​r", "nazism"),
    "zero width space inside a symbol search": ("​卐", "nazism"),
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
    "three loose letters": ("f d p", "profanity"),
    "four loose letters": ("n a z i", "nazism"),
    "racism with a number and repeated letters": ("niiigga", "racism"),
    "racism among marks": ("xXniggerXx", "racism"),
    "stuck repeated": ("AdolfHiiitler99", "nazism"),
    "stuck neonazi": ("OsNeonazistasDoBairro", "nazism"),
    "stuck mengele": ("DrMengeleOficial", "nazism"),
    "swastika": ("卐 Loja", "nazism"),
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
    "He11",
    "He!!",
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
    # The joiner of a compound emoji is not hidden text.
    "👩‍👩‍👧 Familia",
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

    def test_the_readings_of_the_ambiguous_characters_are_capped_not_dropped(self):
        """More ambiguous characters than the cap still read the first ones"""
        name = "H1tler " + "!" * 20

        self.assertIsNotNone(find_offense(name))

    def test_ordinary_names_with_marks_and_numbers_go_through(self):
        for name in ("Copa 2025!", "Loja 1 e 2", "Pinto | Cunha", "Noite 1!1!"):
            with self.subTest(name):
                self.assertIsNone(find_offense(name))

    def test_a_name_with_a_tab_or_a_break_between_words_keeps_the_words_apart(self):
        """A control that is a space is a separator, not hidden text: it must not join two words"""
        self.assertIsNone(find_offense("A\tFDPX"))
        self.assertIsNotNone(find_offense("Time\nFDP"))

    def test_a_run_of_the_same_ambiguous_character_is_read_once(self):
        """He11 and He!! are not heil: a run is one letter, ii or ll, never il"""
        for name in ("He11", "He!!", "he111", "he!!!!!!!!"):
            with self.subTest(name):
                self.assertIsNone(find_offense(name))

    def test_a_name_made_to_be_slow_is_answered_at_once(self):
        """Every one of these cost between 0.2 and 1.1 s before the runs were counted once"""
        slow = {
            "run then n": "!!!!!!" + "n" * 240,
            "run then h": "!!!!!!" + "h" * 120,
            "g around a run": "g" * 100 + "!!!!!!" + "g" * 140,
            "words with marks": "Fala! Oi! " * 25,
            "n and marks": "n!" * 120,
            "i and marks": "i!" * 120,
            "all three marks": "!1|" * 83,
            "mixed": "h!1|n g" * 36,
        }

        for label, name in slow.items():
            with self.subTest(label):
                started = time.perf_counter()
                find_offense(name)

                self.assertLess(time.perf_counter() - started, 0.2)

    def test_sixteen_slow_names_at_once_do_not_hold_the_server(self):
        started = time.perf_counter()
        threads = [
            threading.Thread(target=find_offense, args=("!1|" * 83,)) for _ in range(16)
        ]

        for thread in threads:
            thread.start()

        for thread in threads:
            thread.join()

        self.assertLess(time.perf_counter() - started, 1.0)
