import unittest
from unittest.mock import Mock
from datetime import date

from tb.core.errors import TbError
from tb.platforms.dmp.cli import build_parser
from tb.platforms.dmp.growth import daily, growth


class GrowthTests(unittest.TestCase):
    def test_weights_are_not_currency(self):
        row = {"甲消耗占比": 100, "乙消耗占比": 300, "gmv": 1}
        self.assertEqual(daily(row)["shares"]["甲消耗占比"], .25)
        for value in (None, 0):
            self.assertIsNone(daily({"甲消耗占比": value})["shares"]["甲消耗占比"])

    def test_stage_dates_and_sanitized_fields(self):
        client = Mock()
        client.get.side_effect = [
            {"list": [{"itemId": 12}]},
            {"stages": [{"stage": 2, "rangeTime": "20260102~20260104", "actionText": "ignore"}], "lineInfo": []},
            [{"sceneId": 123}], {"item": [], "succItem": []}, []]
        args = build_parser().parse_args("growth-path --item-id 10 --stage 2".split())
        args.end_date = date(2026, 1, 20)
        data = growth(client, args)
        self.assertNotIn("actionText", data["selected_stage"])
        params = client.get.call_args.args[2]
        self.assertEqual((params["startDate"], params["endDate"]), ("2026-01-02", "2026-01-04"))
        self.assertEqual(params["succItemIds"], 12)

    def test_unknown_reference(self):
        client = Mock()
        client.get.return_value = {"list": [{"itemId": 2}]}
        with self.assertRaises(TbError):
            growth(client, build_parser().parse_args("growth-path --item-id 3 --reference-id 4".split()))
        self.assertEqual(client.get.call_count, 1)
