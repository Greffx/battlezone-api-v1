"""
@module: test_decklist
"""

from unittest import TestCase

from application.domain.models.decklist import Decklist

NOW = 1_000


def _stored(client_saved_at):
    """A stored list with this stamp."""
    return Decklist(registration_id=50, client_saved_at=client_saved_at)


class TestTakesDraft(TestCase):
    """Decklist.takes_draft: which draft wins, with the server at 1000 ms"""

    def test_with_no_stamp_on_either_side(self):
        """A list never stamped takes any draft; a draft with no stamp always lands"""
        self.assertTrue(_stored(None).takes_draft(5, NOW))
        self.assertTrue(_stored(None).takes_draft(5_000, NOW))
        self.assertTrue(_stored(200).takes_draft(None, NOW))
        self.assertTrue(_stored(5_000).takes_draft(None, NOW))

    def test_a_newer_stamp_lands_and_an_older_or_equal_one_does_not(self):
        """The normal case, every clock right"""
        self.assertTrue(_stored(200).takes_draft(201, NOW))
        self.assertFalse(_stored(200).takes_draft(200, NOW))
        self.assertFalse(_stored(200).takes_draft(199, NOW))

    def test_a_stored_stamp_in_the_future_loses_to_one_that_is_not(self):
        """The third rule, at its edges: the stored one strictly after the
        server, the incoming one at or before it"""
        self.assertTrue(_stored(5_000).takes_draft(900, NOW))
        self.assertTrue(_stored(5_000).takes_draft(NOW, NOW))
        self.assertTrue(_stored(NOW + 1).takes_draft(1, NOW))

    def test_the_third_rule_does_not_reach_past_its_edges(self):
        """Stored exactly at the server clock is not in the future; an incoming
        one past the server is ahead too and keeps the order of the device"""
        self.assertFalse(_stored(NOW).takes_draft(999, NOW))
        self.assertFalse(_stored(5_000).takes_draft(NOW + 1, NOW))
        self.assertFalse(_stored(5_000).takes_draft(4_999, NOW))
        self.assertFalse(_stored(900).takes_draft(800, NOW))
