"""五模块离线检查，只使用虚构数据。"""
from datetime import date
import unittest
from unittest.mock import Mock, patch

from tb.core.errors import TbError
from tb.platforms.sycm import business, cli, item


class BusinessTests(unittest.TestCase):
    def setUp(self):
        self.parser = cli.build_parser()
        self.get = Mock(return_value=[])

    def query(self, line):
        return business.fetch(self.parser.parse_args(line.split()), self.get)

    def test_market_and_keyword_period(self):
        result = self.query("market-rank --cate-id 7 --rank newitm_ipv --date 2026-01-02")
        self.assertEqual(result["date"], "2025-12-27")
        self.assertEqual(self.get.call_args.args[1]["rankType"], "newitm_ipv")
        self.get.return_value = {"data": [{"seKeyword": "甲", "payOrderUserCnt": {"value": 1}},
                                          {"seKeyword": "乙", "payOrderUserCnt": {"value": 0}}]}
        result = self.query("search-conversion --days 7 --date 2026-01-02")
        self.assertEqual(result["paid_terms_on_page"], ["甲"])
        self.assertEqual(self.get.call_args.args[1]["orderBy"], "payOrderUserCnt")
        with self.assertRaises(TbError):
            self.query("market-rank --cate-id 0")

    def test_overseas_empty_is_not_an_error(self):
        self.get.side_effect = [{}, []]
        self.assertFalse(self.query("tmall-global")["has_data"])

    def test_rival_paths(self):
        for command, part in [("rival-items", "/item/"), ("rival-shops", "/shop/")]:
            self.query(command+" --page 3")
            self.assertIn(part, self.get.call_args.args[0])
            self.assertEqual(self.get.call_args.args[1]["page"], 3)

    def test_repeat_scope(self):
        self.query("customer-repeat --days 30")
        self.assertIn("hasPurchaseUbyCnt", self.get.call_args.args[1]["indexCodes"])
        self.query("repeat-products")
        self.assertIn("repurchaseTop3ItemId", self.get.call_args.args[1]["indexCodes"])

    def test_traffic_comparison_preserves_missing_values(self):
        current = [{"pageName": "A", "uv": {"value": 0}}, {"pageName": "B", "uv": 5}]
        previous = [{"pageName": "A", "uv": 9}]
        with patch.object(item, "fetch_item_preset", side_effect=[{"data": current}, {"data": previous}]), \
                patch.object(item, "fetch_item_loss_risk", return_value={}):
            report = business.diagnose("traffic-loss", "7", date(2026, 1, 3), None)
        self.assertEqual(report["compare_date"], "2025-12-27")
        self.assertEqual([r["change"] for r in report["channels"]], [-9, None])

    def test_floors_without_exposure_are_not_ranked(self):
        floors = [{"itemExposeUv": 0, "itemLossRate": 1}, {"itemExposeUv": 7, "itemLossRate": 0.3}]
        with patch.object(item, "fetch_item_detail", return_value=dict(floors=floors, overview={})), \
                patch.object(item, "fetch_item_service", return_value={}), \
                patch.object(item, "fetch_item_content", return_value={}):
            report = business.diagnose("item-experience", "7", date(2026, 1, 30), None)
        self.assertEqual(len(report["high_loss_floors"]), 1)
        self.assertEqual(report["content_start"], "2026-01-01")
