from collections import Counter
from pathlib import Path
import os
import unittest

from extension.vote_import import read_voter_cards


@unittest.skipUnless(os.getenv("RUN_VOTE_OCR_FIXTURES"), "requires local OCR fixtures and models")
class VoteCardFixtureTests(unittest.TestCase):
    def test_vote_option_totals(self):
        from rapidocr import RapidOCR

        engine = RapidOCR()
        root = Path(__file__).resolve().parents[1] / "test_imgs" / "votes"
        for folder, expected in (("vote1", {"first": 6, "second": 1}),
                                  ("vote2", {"first": 1, "second": 7})):
            with self.subTest(folder=folder):
                images = sorted((root / folder).glob("*.png"))
                self.assertTrue(images, f"Missing vote fixtures: {root / folder}")
                rows = [row for image in images for row in read_voter_cards(
                    engine(str(image)), ("first", "second", "third")
                )]
                self.assertEqual(Counter(row.choice for row in rows), expected)
                self.assertTrue(all(row.detected_name for row in rows))