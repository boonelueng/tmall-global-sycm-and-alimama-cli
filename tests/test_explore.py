"""只用模拟数据核对洞察查询和导出范围。"""
import json
import shutil
import subprocess
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

from tb.core.errors import TbError
from tb.platforms.alimama import cli, explore
from tb.platforms.dmp import audience, cli as dmp


def component(name, **fields):
    return {"data": {"compList": {"a": {"cname": name, "compExt": fields}}}}


def chart(rows, name="带筛选的图表"):
    return component(name, chartGroup=[{"data": rows}])


def result(value):
    return component("绑定数据流专用", resultList=value)


class ExploreTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.get.return_value = {"info": {"ok": True}, "data": "2026-02-01"}

    def test_forecast_dates_and_gaps(self):
        self.assertEqual(explore.previous_year(date(2024, 2, 29)), date(2023, 2, 28))
        self.client.post.side_effect = [component("下拉框单选", list=[{"cateLevel1Id": 3}]),
                                        chart([{"pv": 0}]), chart([{"ppc": None}])]
        with patch.object(explore, "today", return_value=date(2026, 1, 2)):
            data = explore.forecast(self.client, None)
        self.assertEqual(data["hourly"], [{"pv": 0}])
        self.assertEqual(data["daily"], [{"ppc": None}])
        self.assertEqual(self.client.post.call_args.args[2]["params"]["startTime"], "2025-12-26")

    def test_history_handles_two_update_dates(self):
        self.client.post.side_effect = [component("类目列表", list=[{"cateList": [{"cateId": 12}]}]),
                                        chart([{"theDate": "2026-02-02", "鞋avgPrice": 0}], "词对比"), chart([])]
        data = explore.keyword_history(self.client, " 鞋 ", None, date(2026, 2, 2))
        self.assertEqual((data["date"], data["interval_end"]), ("2026-01-04", "2026-02-01"))
        self.assertEqual(data["daily"][0]["avgPrice"], 0)
        self.assertIsNone(data["daily"][0]["ctr"])
        self.assertEqual(data["category_id"], 12)

    def test_competitors_only_select_own_items(self):
        self.client.post.side_effect = [result([{"itemIds": 7}]), result({"cmpIn": [{"flowCnt": 0}], "cmpOut": []}),
                                        result([{"itemIds": 7}]), result([])]
        data = explore.competitors(self.client, 3, None, None)
        self.assertEqual(data["inflow"], [{"flowCnt": 0}])
        with self.assertRaises(TbError):
            explore.competitors(self.client, 3, None, 8)
        self.assertEqual(explore.competitors(self.client, 3, None, None)["items"], [])
        self.assertEqual(self.client.post.call_count, 4)

    def test_rank_excludes_internal_identifier(self):
        self.client.post.side_effect = [result([{"member_hash_key": "xyz", "rank": 0}]),
                                        component("市场渗透率概况", resultList={"shop": [], "compare": []})]
        self.assertEqual(explore.market_rank(self.client, 3, None)["ranking"], [{"rank": 0}])
        with self.assertRaises(TbError):
            explore.market_rank(self.client, -1, None)

    def test_attribution_changes_only_mode(self):
        with patch.object(explore.insight, "week", return_value={}), patch.object(explore.insight, "benchmark",
                return_value=5), patch.object(explore.insight, "read", return_value={"list": []}) as read:
            explore.attribution(self.client, None)
        one, two = [x.args[2] for x in read.call_args_list]
        self.assertEqual(one["attributionMode"], 1)
        self.assertEqual(two, dict(one, attributionMode=2))

    def test_creative_projection(self):
        with patch.object(cli, "fetch_report", return_value={"data": {"list": [
                {"creativeImagePath": "demo", "operationList": ["x"], "memberId": 123}]}}) as fetch:
            data = cli.creative_assets(self.client, None, date(2026, 1, 7), 2, 5)
        self.assertEqual(data["items"], [{"creativeImagePath": "demo"}])
        self.assertEqual(fetch.call_args.kwargs["page_no"], 2)

    def test_channels_separate_own_and_rival_without_exporting_reference(self):
        args = dmp.build_parser().parse_args(["competition-channels", "--kind", "item"])
        self.assertEqual(args.page_size, 1)
        record = {"id": 7, "entityInfo": {"item_id": 123}, "competitorInfo": {"item_id": 456}}
        self.client.get.side_effect = [{"pager": {}, "list": [record]}, {"intersectionUv": {"clickUv": 0, "rate": 0}}]
        values = [{"competitorId": 123, "base": 0}, {"competitorId": 456, "intervalMin": 2}]
        self.client.post.side_effect = [{"list": [{"click": {"competitorList": values}}]}, {"list": []}, {"list": []}]
        row = dmp.competition_channels(self.client, args, {})["rows"][0]
        self.assertEqual(row["shared_clicks"], {"visitors": 0, "share": 0})
        self.assertEqual(row["channels"][0]["click"], [{"side": "own", "base": 0},
                                                       {"side": "competitor", "intervalMin": 2}])
        self.assertNotIn("competitorId", json.dumps(row))
        self.assertEqual(self.client.post.call_args_list[0].args[2]["entityId"], 123)

    def test_transfer_and_exchange_are_separate(self):
        with patch.object(audience, "asset_context", return_value=({}, None, date(2026, 2, 1), {})):
            self.client.get.return_value = {"transerList": [{"uv": 0}]}
            flow = audience.transfer(self.client, None)
            self.assertEqual(len(flow["transfers"]), 6)
            self.assertEqual(flow["date"], "2026-01-03")
            self.client.get.side_effect = [[{"flowRank": 1, "memberId": 7}], []]
            exchange = audience.peer_exchange(self.client, None)
            self.assertEqual(exchange["inflow"], [{"flowRank": 1}])
            self.assertEqual(exchange["outflow"], [])

    @unittest.skipUnless(shutil.which("node"), "需要 Node 验证插件")
    def test_extension_only_accepts_fixed_queries(self):
        js = (Path(__file__).resolve().parents[1] / "extension/unpacked/background.js").read_text(encoding="utf8")
        rules = js[js.index("const TOKENS"):js.index("// ---- 放行规则结束")]
        self.client.post.side_effect = [component("类目列表", list=[{"cateList": [{"cateId": 12}]}]),
                                        chart([], "词对比"), chart([])]
        explore.keyword_history(self.client, "例子", None, date(2026, 2, 1))
        sample = [c.args[2] for c in self.client.post.call_args_list]
        test = """
        for (const query of queries) {
          const launch = 'https://one.alimama.hk/index.html';
          const url = 'https://one.alimama.hk/cube/triggerDynamicModule.json?bizCode=universalBP';
          const check = () => allowed({launch, url, method:'POST', body:JSON.stringify(query)});
          if (!check()) throw Error('blocked valid query');
          query.params.extra = 1;
          if (check()) throw Error('extra fields allowed');
          delete query.params.extra;
          query.moduleId = -1;
          if (check()) throw Error('unknown module allowed');
        }
        """
        subprocess.run(["node", "-"], input=rules + "\nconst queries=" + json.dumps(sample) + ";\n" + test,
                       check=True, encoding="utf8")
