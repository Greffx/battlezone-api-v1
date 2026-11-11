"""
@module: test_public_customization

The prestige of the public profile and the shape of what a visitor may read of the page.
"""

import json
from unittest import TestCase

from api.mappers.player_mapper import to_profile_response
from application.domain.enums.card_game import CardGame
from application.domain.enums.customization_kind import CustomizationKind
from application.domain.enums.item_rarity import ItemRarity
from application.domain.enums.item_source import ItemSource
from application.domain.enums.profile_motion import ProfileMotion
from application.domain.enums.showcase_key import ShowcaseKey
from application.domain.models.customization_item import CustomizationItem
from application.domain.models.player_customization import Showcase
from application.domain.models.player_item import PlayerItem
from application.domain.models.player_profile import PlayerProfile
from application.domain.models.public_customization import (
    FavoriteCard,
    FavoriteDecklist,
    Prestige,
    PublicCustomization,
    PublicEquipped,
)


class TestPrestige(TestCase):
    """10 XP per tournament, 25 per podium, 50 per win, 100 XP per level from level 1"""

    def test_a_player_who_never_played_is_level_1_with_nothing(self):
        """The starting point"""
        self.assertEqual(
            Prestige.of(tournaments_played=0, podiums=0, wins=0),
            Prestige(level=1, xp=0, level_xp=0, next_level_xp=100),
        )

    def test_the_xp_adds_the_three_counters(self):
        """12 played, 5 podiums, 2 wins: 120 + 125 + 100 = 345 -> level 4, 45 into it"""
        prestige = Prestige.of(tournaments_played=12, podiums=5, wins=2)

        self.assertEqual((prestige.xp, prestige.level, prestige.level_xp), (345, 4, 45))

    def test_the_level_changes_exactly_at_100(self):
        """99 is still level 1, 100 is level 2 with the bar empty"""
        self.assertEqual(Prestige.of(tournaments_played=0, podiums=0, wins=1).level_xp, 50)
        before = Prestige.of(tournaments_played=9, podiums=0, wins=0)
        after = Prestige.of(tournaments_played=10, podiums=0, wins=0)

        self.assertEqual((before.level, before.level_xp), (1, 90))
        self.assertEqual((after.level, after.level_xp), (2, 0))


class TestPublicProfileDoesNotLeak(TestCase):
    """What the page of a player never says to a visitor"""

    def test_the_payload_has_no_possession_id_price_balance_or_contact(self):
        """Only slug, style, kind, name, rarity and variant per item"""
        item = CustomizationItem(
            id=5,
            style_id=1,
            style_slug="champion",
            kind=CustomizationKind.FRAME,
            slug="award-frame",
            name="Coroa do Campeão",
            rarity=ItemRarity.MYTHIC,
            price=999,
        )
        possession = PlayerItem(
            id=77, player_id=3, item_id=5, variant="2026", source=ItemSource.AWARD, item=item
        )
        profile = PlayerProfile(
            player_id=3,
            customization=PublicCustomization(
                bio="oi",
                equipped=PublicEquipped(frame=possession, emblems=[]),
                dim_percent=35,
                motion=ProfileMotion.LIVE,
                accent=0,
                showcases=[Showcase(key=ShowcaseKey.STATS)],
                favorite_decklist=FavoriteDecklist(
                    id=1,
                    name="Deck",
                    game=CardGame.MAGIC,
                    card_count=60,
                    cards=[FavoriteCard(id="x", name="X")],
                ),
                prestige=Prestige.of(tournaments_played=1, podiums=1, wins=1),
            ),
        )

        body = to_profile_response(profile).model_dump(by_alias=True)["customization"]

        self.assertEqual(
            body["equipped"]["frame"],
            {
                "slug": "award-frame",
                "styleSlug": "champion",
                "kind": "frame",
                "name": "Coroa do Campeão",
                "rarity": "mythic",
                "variant": "2026",
            },
        )
        text = json.dumps(body)
        for forbidden in ("price", "999", "playerItemId", "coins", "email", "phone", "isActive"):
            self.assertNotIn(forbidden, text)
        self.assertEqual(
            set(body["favoriteDecklist"]), {"id", "name", "game", "cardCount", "cards"}
        )

    def test_each_slot_answers_its_own_item_and_the_three_emblems_come(self):
        """Background, border, frame, title and emblems are not mixed up or cut"""

        def worn(kind, slug):
            item = CustomizationItem(
                id=1,
                style_id=1,
                style_slug="steel",
                kind=kind,
                slug=slug,
                name=slug,
                rarity=ItemRarity.COMMON,
            )
            return PlayerItem(
                id=1, player_id=3, item_id=1, source=ItemSource.PURCHASE, item=item
            )

        profile = PlayerProfile(
            player_id=3,
            customization=PublicCustomization(
                equipped=PublicEquipped(
                    background=worn(CustomizationKind.BACKGROUND, "bg"),
                    border=worn(CustomizationKind.BORDER, "bd"),
                    frame=worn(CustomizationKind.FRAME, "fr"),
                    title=worn(CustomizationKind.TITLE, "ti"),
                    emblems=[worn(CustomizationKind.EMBLEM, f"em{n}") for n in (1, 2, 3)],
                ),
                dim_percent=35,
                motion=ProfileMotion.LIVE,
                accent=0,
            ),
        )

        equipped = to_profile_response(profile).model_dump(by_alias=True)["customization"][
            "equipped"
        ]

        self.assertEqual(
            [equipped[slot]["slug"] for slot in ("background", "border", "frame", "title")],
            ["bg", "bd", "fr", "ti"],
        )
        self.assertEqual([e["slug"] for e in equipped["emblems"]], ["em1", "em2", "em3"])

    def test_the_prestige_is_a_field_of_the_profile_for_everybody(self):
        """At the top, with the XP of the level apart from the total, personalized or not"""
        profile = PlayerProfile(
            player_id=3, prestige=Prestige.of(tournaments_played=12, podiums=5, wins=2)
        )

        body = to_profile_response(profile).model_dump(by_alias=True)

        self.assertIsNone(body["customization"])
        self.assertEqual(
            body["prestige"], {"level": 4, "xp": 345, "levelXp": 45, "nextLevelXp": 100}
        )

    def test_a_profile_without_customization_answers_null(self):
        """The screen shows the default"""
        body = to_profile_response(PlayerProfile(player_id=3)).model_dump(by_alias=True)

        self.assertIsNone(body["customization"])
