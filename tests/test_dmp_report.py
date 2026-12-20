import io
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch, Mock

from tb.core.errors import ApiFailed, RiskStopped
from tb.platforms.dmp import cli, compare, platform


class ReportTests(unittest.TestCase):
    def test_intersection_reports_platform_limit_without_client_call(self):
        with self.assertRaisesRegex(Exception, "平台未开放"):
            cli.intersection(Mock(), Mock())

    def test_stop_on_challenge_without_logging_private_link(self):
        payload = {"rgv587_flag": True, "ret": ["被挤爆啦"], "data": {"url": "private-link"}}
        with self.assertRaises(RiskStopped) as raised:
            platform.check_payload(None, payload, None, "growth")
        self.assertNotIn("private-link", str(raised.exception))
        self.assertIn("访问拥挤", str(raised.exception))
        with patch.object(cli, "make_client", side_effect=raised.exception), redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["compete-report", "--item-id", "7"]), 3)

    def test_malformed_response_is_distinct(self):
        with self.assertRaises(ApiFailed):
            platform.check_payload(None, {"data": {}}, None, "growth")
        platform.check_payload(None, {"info": {"ok": True}, "data": {}}, None, "growth")

    def test_same_stage_and_missing_metrics(self):
        client = Mock()
        client.post.return_value = {"ipv": {"itemValue": 0, "succItemValue": "1万~2万"}, "cartRate": None}
        sample = {"selected_stage": {"rangeTime": "20260102~20260111"}, "reference_id": 8}
        with patch.object(compare, "growth", return_value=sample), patch.object(compare, "shop_context", return_value=({}, {})):
            report = compare.report(client, Mock(item_id=7))
        body = client.post.call_args.args[2]
        self.assertEqual(body["succItemIds"], ["8"])
        self.assertEqual(body["startDate"], body["succStartDate"])
        self.assertEqual(body["endDate"], body["succEndDate"])
        self.assertEqual(report["indicators"]["ipv"]["itemValue"], 0)
        self.assertEqual(report["indicators"]["ipv"]["succItemValue"], "1万~2万")
        self.assertIsNone(report["indicators"]["cartRate"]["itemValue"])
