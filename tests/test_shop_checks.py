import io
import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tb import privacy, health, regression
from tb.platforms.sycm import chat_report, cli


class PrivacyTests(unittest.TestCase):
    def test_redacts_hits_and_paths(self):
        for secret in ("sk-"+"x"*30, "1"+"3"*11, "示例"+"旗舰店", "private-nick"):
            warnings = list(privacy.scan(secret+".md", secret.encode(), ["private-nick"]))
            self.assertGreaterEqual(len(warnings), 2)
            self.assertNotIn(secret, str(warnings))

    def test_secret_assignments(self):
        for key in ["api_key", "password", "cookie", "账号", "token", "username"]:
            self.assertTrue(list(privacy.hits(key+'="confidential"', [])), key)
        self.assertTrue(list(privacy.hits("password"+"=notpublic", [])))
        self.assertFalse(list(privacy.hits("rate = 0."+"1"*16, [])))

    def test_zip_and_runtime(self):
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w") as z:
            z.writestr("extension/data.csv", "value")
            z.writestr("extension/js/app.js", "sk-" + "a"*25)
        self.assertEqual(len(list(privacy.scan("plugin.zip", raw.getvalue(), []))), 2)
        self.assertTrue(list(privacy.scan(".runtime/session.json", b"", [])))
        self.assertTrue(list(privacy.scan("broken.zip", b"", [])))

    def test_history_keeps_removed_leak(self):
        # 用独立的临时 Git 仓库，避免继承 pre-commit 的暂存区。
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env, clear=True), \
                patch.object(privacy, "ROOT", Path(tmp)):
            def git(*args):
                return privacy.git("-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
                                   "-c", "core.hooksPath=empty-hooks", "-c", "commit.gpgSign=false", *args)
            git("init", "-q")
            path = Path(tmp) / "notes.txt"
            path.write_text("ok")
            git("add", ".")
            git("commit", "-qm", "base")
            old = git("rev-parse", "HEAD").decode().strip()
            path.write_text("sk-" + "x"*25)
            git("add", ".")
            path.write_text("ok")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(privacy.main(["--staged"]), 1)
                self.assertEqual(privacy.main([]), 0)
            git("commit", "-qm", "leak")
            git("add", ".")
            git("commit", "-qm", "clean")
            new = git("rev-parse", "HEAD").decode().strip()
            with patch("sys.stdin", io.StringIO(f"refs/heads/main {new} refs/heads/main {old}\n")), \
                    redirect_stdout(io.StringIO()) as out:
                self.assertEqual(privacy.main(["--pre-push"]), 1)
            self.assertNotIn("x"*25, out.getvalue())


class HealthTests(unittest.TestCase):
    def test_watch_runs_after_change_only(self):
        with patch.object(regression, "snapshot", side_effect=[1, 1, 2, KeyboardInterrupt]), \
                patch.object(subprocess, "run") as run, patch.object(regression.time, "sleep"), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(regression.watch(Path.cwd(), True), 0)
            self.assertEqual(run.call_count, 2)

    def test_previous_day_sample_keeps_original_empty(self):
        bodies = ["ok", '{"data":{"data":[]}}', '{"data":{"data":[{"itemId":{"value":321}}]}}', '{"amount":0}']
        replies = [subprocess.CompletedProcess([], 0, body, "") for body in bodies]
        with tempfile.TemporaryDirectory() as tmp, patch.object(health.modules, "enabled", return_value=["sycm"]), \
                patch.object(subprocess, "run", side_effect=replies) as run, redirect_stdout(io.StringIO()):
            self.assertEqual(health.main(["--out-dir", tmp, "--only", "item-list", "--only", "item-360"]), 0)
            rows = json.loads(next(Path(tmp).glob("*.json")).read_text(encoding="utf8"))
            self.assertEqual([r["状态"] for r in rows], ["正常", "空数据", "正常"])
            self.assertIn("复核正常", rows[1]["说明"])
            self.assertIn("321", run.call_args.args[0])

    def test_catalog_and_valid_examples(self):
        hints = dict(item_id="123", keyword="示例", campaign="456", cate_id="78")
        self.assertEqual(set(health.CASES), set(health.PLATFORMS))
        for platform in health.PLATFORMS:
            commands = health.catalog(platform)
            self.assertEqual(set(health.CASES[platform]), set(commands))
            for name, parser in commands.items():
                args, skip = health.sample(platform, name, parser, hints)
                if skip:
                    self.assertIn(name, health.SPECIAL)
                else:
                    parser.parse_args(args)
                    self.assertNotIn("--execute", args)

    def test_measure_data_and_zeros(self):
        for value in [[], {}, None, {"data": {"data": []}}, {"count": 0}, {"records": 0},
                      {"items": [], "total": 50}, {"products": [{"questions": []}], "topic_counts": {}}]:
            self.assertEqual(health.measure(value), 0)
        self.assertIsNone(health.measure({"amount": 0}))
        self.assertEqual(health.measure({"data": {"dataSource": [{}, {}]}}), 2)

    def test_data_not_in_report_and_stop_on_risk(self):
        replies = [subprocess.CompletedProcess([], 0, "ok", ""),
                   subprocess.CompletedProcess([], 3, "", "验证码 sensitive-sample")]
        with tempfile.TemporaryDirectory() as tmp, patch.object(health.modules, "enabled", return_value=["sycm", "dmp"]), \
                patch.object(subprocess, "run", side_effect=replies) as run, redirect_stdout(io.StringIO()):
            self.assertEqual(health.main(["--out-dir", tmp]), 1)
            self.assertEqual(run.call_count, 2)
            report = next(Path(tmp).glob("*.md")).read_text(encoding="utf8")
            self.assertNotIn("sensitive-sample", report)
            self.assertIn("未测试", report)
            self.assertIn("已停止", report)

    def test_auto_sample(self):
        obj = {"data": {"data": [{"item": {"itemId": 123}}]}}
        hints = {}
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, json.dumps(obj), "")):
            result = health.probe("sycm", "item-list", [], hints, 5)
        self.assertEqual(result[0], "正常")
        self.assertEqual(hints.get("item_id"), "123")

    def test_failure_and_empty(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("test", 1)):
            self.assertEqual(health.probe("dmp", "doctor", [], {}, 1)[0], "失败")
        for body, state in [("[]", "空数据"), ("not-json", "失败"), ('{"amount":0}', "正常")]:
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, body, "")):
                self.assertEqual(health.probe("dmp", "test", [], {}, 1)[0], state)

    def test_missing_sample(self):
        parser = health.catalog("alimama")["insight-keyword-competition"]
        _, note = health.sample("alimama", "insight-keyword-competition", parser, {})
        self.assertIn("--cate-id", note)


class ChatTests(unittest.TestCase):
    def fixture(self):
        buyer, agent = "buyer-example", "agent-example"
        meta = dict(dataId="one", isSellerFst="0", isUnReply=False, buyerNick=buyer, accountNick=agent)
        return {"date": "2026-01-02", "sessions": [{"meta": meta, "messages": [
            dict(userNickFrom=agent, gmtCreated="2026-01-02 13:20:00", msg="现在可以发货"),
            dict(userNickFrom=buyer, gmtCreated="2026-01-02 13:19:00", msg="几时发货？等不及了，电话"+"1"*11),
            dict(userNickFrom="system", gmtCreated="13:21", msg="太贵了"),
        ]}]}

    def test_dedup_and_roles(self):
        report = chat_report.render([self.fixture(), self.fixture()])
        for value in ("去重 1", "买家发起", "已回复", "1/1/1", "60 秒", "发货时效", "时效顾虑", "已识别后续回复"):
            self.assertIn(value, report)
        for value in ("buyer-example", "agent-example", "1"*11, "等不及", "价格顾虑"):
            self.assertNotIn(value, report)

    def test_unanswered(self):
        batch = self.fixture()
        batch["sessions"][0]["meta"]["isUnReply"] = "1"
        report = chat_report.render([batch])
        self.assertIn("平台标记未回复", report)
        self.assertIn("未回复 1 次", report)

    def test_report_offline_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(cli, "load_taobao_cookies") as load:
            src, dst = Path(tmp)/"messages.json", Path(tmp)/"result.md"
            src.write_text(json.dumps(self.fixture()), encoding="utf8")
            cmd = cli.build_parser().parse_args(["chat-report", "--input", str(src), "--out", str(dst)])
            with redirect_stdout(io.StringIO()):
                cmd.func(cmd)
            self.assertIn("发货时效", dst.read_text(encoding="utf8"))
            with self.assertRaises(chat_report.TbError):
                cmd.func(cmd)
            load.assert_not_called()

    def test_authorization_and_invalid_input(self):
        cmd = cli.build_parser().parse_args(["chat-report", "--date", "2026-01-01"])
        with self.assertRaises(chat_report.TbError):
            cmd.func(cmd)
        with self.assertRaises(ValueError):
            chat_report.render([{"sessions": ["bad"]}])
        self.assertIn("样本不足", chat_report.render([{"sessions": []}]))

    def test_live_report_uses_in_memory_fetch(self):
        cmd = cli.build_parser().parse_args(["chat-report", "--date", "2026-01-02", "--allow-chats"])
        row = dict(self.fixture()["sessions"][0]["meta"], dateId="date", sellerId="s", buyerId="b", accountId="a")
        payload = {"data": {"count": 1, "dataSource": [row]}}
        with patch.object(cli, "load_taobao_cookies"), patch.object(cli, "fetch_consultation_list", return_value=payload), \
                patch.object(cli, "fetch_chat_detail_all_pages", return_value=self.fixture()["sessions"][0]["messages"]), \
                redirect_stdout(io.StringIO()) as out:
            cmd.func(cmd)
        self.assertIn("时效顾虑", out.getvalue())
        self.assertNotIn("buyer-example", out.getvalue())
