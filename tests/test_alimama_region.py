import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from tb.platforms.alimama import cli, region


def sample(key=1, cost=10, amount=0):
    return dict(cityId=key, cityName="测试城", charge=cost, alipayInshopAmt=amount,
                alipayInshopNum=int(amount > 0), cartInshopNum=0, click=5, adPv=30)


def page(*rows, count=None):
    return {"data": {"count": len(rows) if count is None else count, "list": list(rows)}}


class RegionTests(unittest.TestCase):
    def test_pagination(self):
        fetch = Mock(side_effect=[page(sample(), count=2), page(sample(2), count=2)])
        self.assertEqual(len(region.read_area(fetch, "city", "a", "b", 15)), 2)
        self.assertEqual(fetch.call_args.kwargs["offset"], 1)
        self.assertEqual(fetch.call_args.kwargs["order_field"], "cityId")

    def test_sorted_after_pagination(self):
        fetch = Mock(side_effect=[page(sample(2, 0), count=2), page(sample(1, 15), count=2)])
        rows = region.read_area(fetch, "city", "a", "b", 15)
        self.assertEqual(list(rows), ["1", "2"])

    @patch.object(cli, "fetch_report", return_value=page())
    def test_windows(self, fetch):
        parser = cli.build_parser()
        for name, starts in [("region-waste", ["2026-12-07"]),
                             ("region-trend", ["2026-12-07", "2026-11-29"]),
                             ("region-compare", ["2026-12-07", "2026-11-29", "2026-11-14"])]:
            fetch.reset_mock()
            args = parser.parse_args([name, "--end-date", "2026-12-13", "--dim", "province"])
            with patch("builtins.print"):
                args.func(args)
            self.assertEqual([c.kwargs["start_date"] for c in fetch.call_args_list], starts)
            self.assertEqual(fetch.call_args.kwargs["dimension"], "province")

    def test_bad_data(self):
        for data in [page(sample(), sample()), page(sample() | {"cartInshopNum": None}),
                     page(count=3), {"data": {}}]:
            with self.assertRaises(ValueError):
                region.read_area(Mock(return_value=data), "city", "a", "b", 15)

    def test_analysis(self):
        def read(*rows):
            return region.read_area(Mock(return_value=page(*rows)), "city", "a", "b", 15)
        periods = {7: read(sample(), sample(2, 20, 40), sample(3, 0)),
                   15: read(sample(1, 30, 50)), 30: read(sample(1, 45, 50), sample(4))}
        data = region.analyze(periods, 10, 2)
        self.assertEqual(data["投产下降"][0]["此前8天ROI"], 2.5)
        self.assertEqual(len(data["无成交无加购"]), 1)
        self.assertEqual(data["达到目标"][0]["地域ID"], "2")
        self.assertIsNone(data["对比"][1]["7天花费"])
        self.assertIsNone(periods[7]["3"]["ROI"])

    @patch.object(cli, "fetch_report", return_value=page(sample()))
    def test_commands(self, fetch):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "result.json"
            for cmd in region.LABELS:
                args = cli.build_parser().parse_args([cmd, "--raw", "--out", str(dest),
                                                       "--end-date", "2026-12-13"])
                args.func(args)
                self.assertTrue(json.loads(dest.read_text(encoding="utf8"))["数据"])
                self.assertEqual(fetch.call_args.kwargs["end_date"], "2026-12-13")
            dest = dest.with_suffix(".zip")
            args = cli.build_parser().parse_args(["region-export", "--date", "2026-12-03",
                                                   "--out", str(dest)])
            args.func(args)
            self.assertEqual(fetch.call_args.kwargs["end_date"], "2026-12-03")
            with zipfile.ZipFile(dest) as z:
                self.assertIn("测试城", z.read("result.csv").decode("utf-8-sig"))

    @patch.object(cli, "fetch_promo_campaigns", return_value=page(
        dict(campaignId=1, launchAreaStrList=["all"]), dict(campaignId=2)))
    def test_status(self, fetch):
        args = cli.build_parser().parse_args(["region-status", "--biz", "keyword", "--raw"])
        with patch("builtins.print") as output:
            args.func(args)
        rows = json.loads(output.call_args.args[0])
        self.assertEqual([r["地域设置"] for r in rows], ["全部", "平台未返回"])
        self.assertFalse(fetch.call_args.kwargs["adgroup_required"])
