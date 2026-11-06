"""
@module: test_player_customization
"""

from unittest import TestCase

from application.domain.enums.customization_kind import CustomizationKind
from application.domain.enums.showcase_key import ShowcaseKey
from application.domain.models.player_customization import (
    MAX_EMBLEMS,
    PlayerCustomization,
    default_showcases,
)


class TestPlayerCustomization(TestCase):
    """The defaults and the auto-equip of a purchase"""

    def test_defaults_equip_nothing_and_show_the_four_sections(self):
        custom = PlayerCustomization(player_id=1)

        self.assertEqual(custom.equipped_ids(), set())
        self.assertEqual(custom.dim_percent, 35)
        self.assertEqual(
            [s.key for s in custom.showcases],
            [ShowcaseKey.EMBLEMS, ShowcaseKey.STATS, ShowcaseKey.DECKLIST, ShowcaseKey.RESULTS],
        )
        self.assertTrue(all(s.visible for s in custom.showcases))

    def test_default_showcases_is_a_new_list_each_time(self):
        self.assertIsNot(default_showcases(), default_showcases())

    def test_slot_kind_replaces_what_was_there(self):
        custom = PlayerCustomization(player_id=1, border_id=7)

        self.assertTrue(custom.equip_purchased(CustomizationKind.BORDER, 8))

        self.assertEqual(custom.border_id, 8)
        self.assertEqual(custom.equipped_ids(), {8})

    def test_emblem_goes_to_the_end_of_the_list(self):
        custom = PlayerCustomization(player_id=1, emblem_ids=[5])

        self.assertTrue(custom.equip_purchased(CustomizationKind.EMBLEM, 9))

        self.assertEqual(custom.emblem_ids, [5, 9])

    def test_emblem_stays_in_the_possessions_when_the_list_is_full(self):
        custom = PlayerCustomization(player_id=1, emblem_ids=list(range(MAX_EMBLEMS)))

        self.assertFalse(custom.equip_purchased(CustomizationKind.EMBLEM, 99))

        self.assertEqual(custom.emblem_ids, [0, 1, 2])
