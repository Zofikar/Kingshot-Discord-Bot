import unittest

from extension.vote_import import ImportRow, resolve_ballots


class VoteImportTests(unittest.TestCase):
    def resolve(self, rows, preferred=None):
        return resolve_ballots(rows, {"42"}, {"YES", "NO"}, preferred or {})

    def test_overlap_and_excluded_row(self):
        row = ImportRow("Alice", "YES", "123", "42")
        self.assertEqual(self.resolve([row, row, ImportRow("unknown", "", excluded=True)]),
                         ({"42": "YES"}, []))

    def test_preferred_player(self):
        rows = [ImportRow("Alice", "YES", "123", "42"), ImportRow("Bob", "NO", "456", "42")]
        self.assertTrue(self.resolve(rows)[1])
        self.assertTrue(self.resolve(rows, {"42": "789"})[1])
        self.assertEqual(self.resolve(rows, {"42": "456"}), ({"42": "NO"}, []))

    def test_conflicting_observations_require_correction(self):
        rows = [ImportRow("Alice", "YES", "123", "42"), ImportRow("Alice", "NO", "123", "42")]
        ballots, errors = self.resolve(rows, {"42": "123"})
        self.assertEqual(ballots, {})
        self.assertIn("conflicting entries", errors[0])
        rows[1].choice = "YES"
        self.assertEqual(self.resolve(rows), ({"42": "YES"}, []))

    def test_unresolved_rows_block_entire_preview(self):
        rows = [ImportRow("Alice", "YES", "123", "42"), ImportRow("unknown", "NO")]
        ballots, errors = self.resolve(rows)
        self.assertEqual(ballots, {})
        self.assertIn("Row 2", errors[0])