"""万相台国际洞察离线测试，不连接店铺。"""
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

from tb.core.errors import TbError
from tb.platforms.alimama import cli, insight


def response(data):
    return {"info": {"ok": True}, "data": data}


def component(name, **fields):
    return {"data": {"compList": {"example": {"cname": name, "compExt": fields}}}}


class InsightTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()

    def test_week_and_previous_week_across_year(self):
        self.client.get.return_value = response("2026-01-04")
        self.assertEqual(insight.week(self.client, "universalRoi", None), {
            "beginDate": "2025-12-29", "endDate": "2026-01-04",
            "peerBeginDate": "2025-12-22", "peerEndDate": "2025-12-28",
        })
        with self.assertRaises(TbError):
            insight.week(self.client, "universalRoi", date(2026, 1, 5))

    def test_grass_effect_excludes_unsettled_days(self):
        self.client.get.side_effect = [response("2026-03-31"), response({}), response({})]
        result = insight.grass_effect(self.client, None, None)
        self.assertEqual((result["date"], result["end_date"]), ("2026-01-31", "2026-03-01"))
        with self.assertRaises(TbError):
            insight.date_range(date(2026, 3, 2), date(2026, 3, 1), date(2026, 3, 3), 30)

    def test_crowd_excludes_internal_fields(self):
        self.client.get.return_value = response({"list": [{"crowdName": "A", "appKey": "test", "expression": {}}]})
        self.assertEqual(insight.saved_crowds(self.client, 1, 10)["crowds"], [{"crowdName": "A"}])

    def test_competition_filters_and_zero_values(self):
        self.client.get.return_value = response("2026-12-07")
        self.client.post.return_value = component("带筛选的图表", chartGroup=[{"data": [{"marketShare": 0}]}])
        result = insight.keyword_competition(self.client, 123, date(2026, 12, 6))
        self.assertEqual(result["keywords"], [{"marketShare": 0}])
        self.assertEqual(self.client.post.call_args.args[2], {
            "moduleId": 5686, "bizCode": "universalBP",
            "params": {"catelv2Id": 123, "wordType": "E", "dataType": 1,
                       "startTime": "2026-11-30", "endTime": "2026-12-06"},
        })

    def test_missing_data_and_empty_results_are_distinct(self):
        self.client.post.return_value = {"data": {"compList": None}}
        with self.assertRaises(TbError):
            insight.industry_events(self.client)
        self.client.post.return_value = component("未来30天重要节点活动", list=[])
        self.assertEqual(insight.industry_events(self.client)["events"], [])
        self.client.get.return_value = response(None)
        with self.assertRaises(TbError):
            insight.saved_crowds(self.client, 1, 10)

    def test_keyword_exports_all_or_limited(self):
        parser = cli.build_parser()
        cases = [
            (["insight-keyword-trends"], "topics",
             component("可切换趋势列表", list=[{"topicId": i} for i in range(99)]), 99),
            (["insight-keyword-traffic", "示例"], "keywords",
             {"count": 51, "list": [{"word": str(i)} for i in range(51)]}, 51),
        ]
        with tempfile.TemporaryDirectory() as folder, patch.object(cli, "load_alimama_cookies") as load:
            path = Path(folder) / "result.json"
            for command, key, payload, count in cases:
                load.return_value.client.post.return_value = payload
                for extra, expected in [([], count), (["--limit", "5"], 5)]:
                    args = parser.parse_args(command + extra + ["--out", str(path)])
                    args.func(args)
                    result = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual(result["total"], count)
                    self.assertEqual(len(result[key]), expected)
