import unittest
from unittest.mock import Mock

from tb.core.errors import TbError
from tb.platforms.dmp.cli import build_parser, opportunity


class MarketTests(unittest.TestCase):
    def test_period_and_separate_tracks(self):
        c = Mock()
        c.get.side_effect = ["2026-01-02", {"list": [{"propertyId": 8}, {"propertyId": "9"}]}]
        c.post.side_effect = [{"market": {}}, {"rows": []}, {"list": [{"rank": 1}]}, {"list": []}]
        args = build_parser().parse_args("market-opportunity --cate-id 7 --property-id 9".split())
        result = opportunity(c, args)
        self.assertEqual(result["date"], "2025-12-27")
        self.assertEqual(result["shop_tracks"], [])
        self.assertEqual(len(result["category_tracks"]), 1)
        bodies = [call.args[2] for call in c.post.call_args_list]
        self.assertEqual(bodies[1]["propertyId"], 9)
        self.assertEqual([b["chanceCode"] for b in bodies[2:]], ["CATE", "SHOP"])

    def test_unknown_property(self):
        c = Mock()
        c.get.side_effect = ["2026-01-02", {"list": []}]
        args = build_parser().parse_args("market-opportunity --cate-id 7 --property-id 9".split())
        with self.assertRaises(TbError):
            opportunity(c, args)
        c.post.assert_not_called()
