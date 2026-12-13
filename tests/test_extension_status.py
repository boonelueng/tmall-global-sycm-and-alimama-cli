"""只用临时目录测试插件版本识别。"""
import json
import tempfile
import unittest
from pathlib import Path

from tb.core.extension import Installed, find_installed, status


class ExtensionStatusTests(unittest.TestCase):
    def test_unknown_version_is_not_an_old_version(self):
        ok, note = status([Installed("Chrome", "Default", None, True, None)])
        self.assertFalse(ok)
        self.assertIn("未能确认版本", note)
        self.assertNotIn("移除", note)
        self.assertIn("需要", status([Installed("Chrome", "Default", None, True, "0.1.0")])[1])

    def test_find_path_in_second_record_and_keep_disabled_state(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            profile = root / "Default"
            folder = profile / "Extensions" / "example"
            folder.mkdir(parents=True)
            (folder / "manifest.json").write_text('{"version":"1.0.0"}', encoding="utf-8")

            def save(file, entry):
                prefs = {"extensions": {"settings": {"example": entry}}}
                (profile / file).write_text(json.dumps(prefs), encoding="utf-8")

            save("Preferences", {"path": "example"})
            for entry, enabled in [({}, True), ({"state": 0}, False)]:
                save("Secure Preferences", entry)
                found = find_installed(frozenset({"example"}), [("Chrome", root)])
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0].version, "1.0.0")
                self.assertEqual(found[0].enabled, enabled)
