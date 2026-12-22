import unittest
from unittest.mock import patch

from extension.vote_import import ImportRow, identify_voters_for_vote


class VoteIdentityTests(unittest.IsolatedAsyncioTestCase):
    @patch("extension.providers.mightpulse.fetch_alliance_roster")
    async def test_resolve_unique_ids_and_preserve_ambiguity(self, fetch):
        fetch.side_effect = [
            [{"governor_id": 101, "nick_name": "Domi Kitty"},
             {"governor_id": 102, "nick_name": "Natalie"}],
            [{"governor_id": 101, "nick_name": "Domi Kitty"},
             {"governor_id": 103, "nick_name": "Natalie"},
             {"governor_id": 104, "nick_name": "Unknown", "kid": 99}],
        ]
        rows = [ImportRow("DomiKitty", "yes"), ImportRow("Natalie", "yes"),
                ImportRow("Unknown", "yes"), ImportRow("Manual", "yes", "900")]
        vote = {"electorate": '[{"aid": 1, "abbr": "ONE"}, {"aid": 2, "abbr": "TWO"}, {"aid": 1, "abbr": "ONE"}]'}
        candidates, warnings = await identify_voters_for_vote(rows, 42, vote)
        self.assertEqual([row.player_id for row in rows], ["101", None, None, "900"])
        self.assertIsNone(rows[0].alliance)
        self.assertEqual({candidate.governor_id for candidate in candidates[2]}, {"102", "103"})
        self.assertEqual([call.args for call in fetch.await_args_list], [(42, "ONE"), (42, "TWO")])
        self.assertFalse(warnings)

    @patch("extension.providers.mightpulse.fetch_alliance_roster")
    async def test_partial_lookup_keeps_suggestions_but_does_not_assign(self, fetch):
        fetch.side_effect = [[{"governor_id": 101, "nick_name": "AMD"}], None]
        row = ImportRow("AMD", "yes")
        vote = {"electorate": '[{"aid": 1, "abbr": "ONE"}, {"aid": 2, "abbr": "TWO"}]'}
        candidates, warnings = await identify_voters_for_vote([row], 42, vote)
        self.assertIsNone(row.player_id)
        self.assertEqual(candidates[1][0].governor_id, "101")
        self.assertIn("TWO", warnings[0])

    @patch("extension.providers.mightpulse.fetch_alliance_roster")
    async def test_missing_nap_tag_does_not_fall_back_to_broader_search(self, fetch):
        row = ImportRow("AMD", "yes")
        candidates, warnings = await identify_voters_for_vote(
            [row], 42, {"electorate": '[{"aid": 1, "abbr": "ONE"}, {"aid": 2}]'},
        )
        fetch.assert_not_awaited()
        self.assertEqual(candidates, {})
        self.assertTrue(warnings)
        self.assertIsNone(row.player_id)