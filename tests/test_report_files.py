import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from openpyxl import load_workbook
from tb.core import official
from tb.core.report_files import archive, process
from tb.platforms.alimama import cli


class Reports(unittest.TestCase):
    def test_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.zip"
            product_id = "00" + "123456789" * 2
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("../escape.csv", f"商品,备注\n{product_id},=1+1".encode("gb18030"))
            csv, excel = process(path, True, True)
            self.assertEqual(Path(csv).parent, path.parent)
            wb = load_workbook(excel)
            self.assertEqual(wb.active["A2"].value, product_id)
            self.assertEqual(wb.active["B2"].data_type, "s")
            wb.close()
            with self.assertRaises(official.TbError):
                archive(path.parent, "..", "", "abc")

    @patch.object(official.time, "sleep")
    @patch.object(official, "make_client")
    def test_batch(self, client, sleep):
        session = client.return_value.session
        session.server.version_of.return_value = "1.3.0"
        task = Mock(text='{"tasks":[{"name":"abc","status":"生成成功"}]}')
        session._reply.side_effect = [Mock(text='{"name":"abc"}'), TimeoutError(), task] * 10
        args = cli.build_parser().parse_args(["download", "all", "--status-only"])
        self.assertEqual(len(official.run(args, cli.ALIMAMA)), 10)
        actions = [c.args[0]["official"]["action"] for c in session.server.submit.call_args_list]
        self.assertEqual(actions.count("create"), 10)
        self.assertEqual(actions.count("tasks"), 20)

    @patch.object(official, "make_client")
    def test_skip(self, client):
        session = client.return_value.session
        session.server.version_of.return_value = "1.3.0"
        session._reply.return_value = Mock(text='{"tasks":[{"name":"abc","status":"生成成功"}]}')
        with tempfile.TemporaryDirectory() as folder:
            with zipfile.ZipFile(Path(folder) / "abc.zip", "w") as z:
                z.writestr("abc.csv", "a,b")
            args = cli.build_parser().parse_args(["download-history", "--name", "abc",
                "--skip-existing", "--save-dir", folder, "--page", "2"])
            self.assertTrue(official.run(args, cli.ALIMAMA)["skipped"])
            session.server.submit.assert_called_once_with({"official":{"action":"tasks","page":2}}, 85)
