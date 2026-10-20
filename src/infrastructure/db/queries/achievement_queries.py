"""
@module: achievement queries
"""

# The badges of one player, as the public profile prints them.
#
# Latest first: an insignia is news, and a profile shows what somebody just
# earned before what they earned a year ago. The id breaks the tie so two
# achievements written in the same transaction keep a stable order between
# reads, and so a row whose `acquired_at` was never filled still has a place
# in the list instead of floating.
#
# NULLS LAST for the same reason: the column is nullable, and a row with no
# date cannot claim to be the newest thing the player did.
#
# No join to the player: the profile already knows who it is about, and the
# player row holds the e-mail and the phone copied from the account. There is
# nothing to gain here and a contact leak to lose.
LIST_ACHIEVEMENTS_BY_PLAYER = """
    SELECT
        id,
        player_id,
        name,
        description,
        acquired_at
    FROM achievement
    WHERE player_id = %(player_id)s
    ORDER BY acquired_at DESC NULLS LAST, id DESC
"""
