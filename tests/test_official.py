import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from tb.core import official
from tb.platforms.alimama import cli


class OfficialTest(unittest.TestCase):
    @patch.object(official, "make_client")
    def test_custom_directory(self, client):
        from tb.platforms.dmp import cli as dmp
        session = client.return_value.session
        session.server.version_of.return_value = "1.1.0"
        session._reply.return_value = Mock(text='{"file":"YSxi"}')
        with tempfile.TemporaryDirectory() as root:
            default = Path(root) / "默认"
            dest = Path(root) / "自定义 文件夹" / "人群"
            parser = dmp.build_parser()
            with patch.dict("os.environ", TB_REPORT_DIR=str(default)):
                for folder, extra in [(dest, ["--save-dir", str(dest)]), (default, [])]:
                    args = parser.parse_args(["download", *extra])
                    path = Path(official.run(args, dmp.DMP)["path"])
                    self.assertEqual(path.parent, folder)
                    self.assertEqual(path.read_bytes(), b"a,b")

    def test_files(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("report.csv", b"a,b")
        self.assertEqual(official.verify(buf.getvalue()), ".zip")
        for bad in [b"", b"<html>error", b'{"message":"expired"}', buf.getvalue()[:25]]:
            with self.assertRaises(official.TbError):
                official.verify(bad)
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder) / "t.csv"
            official.save(b"a,b", dest, "t")
            with self.assertRaises(FileExistsError):
                official.save(b"x,y", dest, "t")
            self.assertEqual(dest.read_bytes(), b"a,b")

    @patch.object(official, "make_client")
    def test_exact_name(self, client):
        session = client.return_value.session
        session.server.version_of.return_value = "1.1.0"
        session._reply.side_effect = [Mock(text='{"name":"abc"}'),
            Mock(text='{"tasks":[{"name":"abc1","status":"生成成功"},{"name":"abc","status":"生成成功"}]}')]
        p = cli.build_parser()
        for kind in official.TYPES:
            args = p.parse_args(["download", kind, "--status-only"])
        self.assertEqual(official.run(args, cli.ALIMAMA)["name"], "abc")
        self.assertEqual(session.server.submit.call_count, 2)
