import unittest
from unittest.mock import Mock

from tb.platforms.dmp.cli import build_parser, detect


class DetectionTest(unittest.TestCase):
    def test_shop_and_item(self):
        c = Mock()
        c.get.return_value = {"all": [
            {"recallMethod": "star", "attentionStatus": False, "competitiveScore": 0,
             "competitorInfo": {"shop_id": 8, "hidden": 1}},
            {"recallMethod": "star", "attentionStatus": True},
            {"recallMethod": "star"}, {"recallMethod": "keyword", "attentionStatus": False}]}
        parser = build_parser()
        self.assertEqual(len(detect(c, parser.parse_args(["competition-detect"]))["rows"]), 4)
        self.assertNotIn("entityId", c.get.call_args.args[2])
        args = parser.parse_args("competition-detect --item-id 7 --method star --unfollowed".split())
        report = detect(c, args)
        self.assertEqual(c.get.call_args.args[2]["entityId"], 7)
        self.assertEqual(report["matched"], 1)
        self.assertNotIn("hidden", report["rows"][0])
        self.assertEqual(report["rows"][0]["score"], 0)
