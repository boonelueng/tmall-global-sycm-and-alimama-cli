"""运行本地测试，用临时目录隔离状态，禁止测试代码创建网络连接。"""
import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


def snapshot(root):
    sources = [root / name for name in ("tb", "tests", "scripts", "extension/unpacked")]
    return {p: (p.stat().st_mtime_ns, p.stat().st_size) for folder in sources for p in folder.rglob("*")
            if p.is_file() and p.suffix in {".py", ".json", ".cmd", ".sh", ".js", ".html"}}


def watch(root, verbose):
    command = [sys.executable, "-m", "tb", "regression"] + (["-v"] if verbose else [])
    last = None
    try:
        while True:
            try:
                current = snapshot(root)
            except FileNotFoundError:
                continue
            if current != last:
                last = current
                result = subprocess.run(command, cwd=root)
                print(("通过" if not result.returncode else "失败") + "，等待文件变化。按 Ctrl+C 结束。", flush=True)
            time.sleep(2)
    except KeyboardInterrupt:
        return 0


def main(argv):
    p = argparse.ArgumentParser(prog="tb regression", description="离线回归测试，不连接取数桥")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--watch", action="store_true", help="前台持续检测代码改动并重跑测试，Ctrl+C 结束")
    a = p.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    folder = root / "tests"
    if not folder.is_dir():
        print("未找到测试目录。")
        return 1
    if a.watch:
        return watch(root, a.verbose)
    with tempfile.TemporaryDirectory() as tmp:
        env = {k: v for k, v in os.environ.items() if k not in ("TB_ACCOUNT", "TB_SHOP", "TB_BROWSER")}
        env.update(TB_STATE_ROOT=tmp, TB_MACHINE_ROOT=tmp)
        with patch.dict(os.environ, env, clear=True), \
             patch.object(socket.socket, "connect", side_effect=AssertionError("离线测试不能联网")):
            suite = unittest.defaultTestLoader.discover(str(folder))
            if not suite.countTestCases():
                print("未发现测试用例。")
                return 1
            result = unittest.TextTestRunner(verbosity=2 if a.verbose else 1).run(suite)
            return int(not result.wasSuccessful())
