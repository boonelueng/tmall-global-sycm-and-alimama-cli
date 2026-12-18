"""官方报表原件。只调用取数桥的固定报表操作。"""
import base64
import io
import json
import os
import re
import time
import sys
from .paths import state_root
import zipfile
from pathlib import Path

from .bridge import BridgeError, version_tuple
from .errors import TbError
from .transport import make_client

TYPES = "account campaign adgroup bidword item_promotion crowd creative area other_promotion coupon".split()


def verify(data):
    if data.startswith(b"PK"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if sum(i.file_size for i in z.infolist()) > 256_000_000:
                    raise TbError("解压后超过 256 MB，停止检查")
                if z.testzip() is None:
                    if "xl/workbook.xml" in z.namelist():
                        return ".xlsx"
                    if any(i.file_size and i.filename.lower().endswith((".csv", ".xlsx")) for i in z.infolist()):
                        return ".zip"
        except (zipfile.BadZipFile, RuntimeError, EOFError) as exc:
            raise TbError("压缩包不完整") from exc
    elif data.startswith(bytes.fromhex("d0cf11e0a1b11ae1")) and len(data) >= 512:
        return ".xls"
    else:
        header = data.removeprefix(b"\xef\xbb\xbf").lstrip().splitlines()
        if header and not header[0].startswith((b"<", b"{", b"[")) and any(x in header[0] for x in (b",", b"\t")):
            return ".csv"
    raise TbError("未识别有效报表，拒绝保存")


def save(data, out, stem, directory=None):
    suffix = verify(data)
    path = out or (directory or Path.home() / "Downloads") / (stem + suffix)
    if path.suffix.lower() != suffix:
        raise TbError(f"官方文件为 {suffix}，请使用正确后缀")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as f:
        f.write(data)
    return {"path": str(path), "bytes": len(data)}


def run(args, platform, session=None):
    from .report_files import archive, process
    if getattr(args, "report", None) == "all":
        import copy
        if args.out:
            raise TbError("批量请用 --save-dir")
        session = make_client(platform).session
        results = {}
        for kind in TYPES:
            item = copy.copy(args)
            item.report = kind
            try:
                results[kind] = run(item, platform, session)
            except (TbError, BridgeError, OSError, ValueError) as exc:
                raise TbError(f"{kind} 失败，已完成 {list(results)}：{exc}") from exc
        return results
    directory = None
    if hasattr(args, "save_dir") and not args.out and not getattr(args, "status_only", False):
        directory = args.save_dir
        if directory is None and os.environ.get("TB_REPORT_DIR"):
            directory = Path(os.environ["TB_REPORT_DIR"])
        if directory is not None:
            directory.mkdir(parents=True, exist_ok=True)
    session = session or make_client(platform).session
    server = session.server
    if version_tuple(server.version_of(server.bound)) < version_tuple("1.1.0"):
        raise TbError("官方文件功能需要重新加载取数桥国际版 1.1.0")

    def call(action, **kwargs):
        retries = getattr(args, "retries", 0) if action == "tasks" else 0
        for attempt in range(retries + 1):
            try:
                result = server.submit({"official": {"action": action, **kwargs}}, 85)
                return json.loads(session._reply(result).text)
            except (BridgeError, TimeoutError):
                if attempt == retries:
                    raise
                time.sleep(3)

    if platform.name == "dmp":
        result = call("audience")
        return save(base64.b64decode(result["file"], validate=True), args.out,
                    "人群报表_" + time.strftime("%Y%m%d_%H%M%S"), directory)
    page = getattr(args, "page", 1)
    if page < 1:
        raise TbError("页码从 1 开始")
    if page > 1 and version_tuple(server.version_of(server.bound)) < version_tuple("1.3.0"):
        raise TbError("翻页需要取数桥 1.3.0")
    if args.mode == "tasks":
        return call("tasks", page=page)
    name = args.name
    if args.mode == "create":
        name = call("create", type=args.report)["name"]
        print(f"已点击确认，待核实任务 {name}", file=sys.stderr)
    if not re.fullmatch(r"[\w\- ()（）]{1,120}", name):
        raise TbError("请使用列表中不含路径符号的完整任务名")
    until = time.monotonic() + args.wait
    remaining = args.retries if args.wait else 0
    while True:
        hits = [t for t in call("tasks", page=page)["tasks"] if t["name"] == name]
        if len(hits) > 1 or (hits and "失败" in hits[0]["status"]):
            raise TbError(f"{name} 重名或生成失败，请核对下载管理")
        if hits and "生成成功" in hits[0]["status"]:
            break
        if time.monotonic() >= until and remaining and args.wait:
            remaining -= 1
            until = time.monotonic() + min(15, args.wait)
        if time.monotonic() >= until:
            raise TbError(f"暂未找到已完成的 {name}，请稍后用 download-history 查询，勿重复创建")
        time.sleep(6)
    if args.status_only:
        return hits[0]
    folder = args.download_dir
    if args.archive:
        if args.out:
            raise TbError("归档请用 --save-dir")
        directory = archive(directory or folder, args.archive, hits[0]["range"], name)
        directory.mkdir(parents=True, exist_ok=True)
    target = (directory or folder) / (name + ".zip")
    if args.skip_existing and not args.out and target.is_file() and not target.is_symlink():
        if verify(target.read_bytes()) == ".zip":
            return {**hits[0], "path": str(target), "skipped": True,
                    "outputs": process(target, args.extract, args.xlsx, reuse=True)}
    before = set(folder.iterdir())
    call("get", name=name, page=page)
    for _ in range(60):
        files = [p for p in folder.iterdir() if p not in before and p.is_file() and not p.is_symlink()
                 and re.fullmatch(re.escape(name) + r"(?: \(\d+\))?\.zip", p.name, re.I)]
        if len(files) > 1:
            raise TbError("同名下载不唯一")
        if files:
            raw = files[0].read_bytes()
            if verify(raw) != ".zip":
                raise TbError("万相台未返回 ZIP")
            result = {"path": str(files[0]), "bytes": len(raw)}
            if args.out or (directory and not directory.samefile(folder)):
                result = save(raw, args.out, name, directory)
            if args.extract or args.xlsx:
                result["outputs"] = process(Path(result["path"]), args.extract, args.xlsx)
            return {**hits[0], **result}
        time.sleep(1)
    raise TbError(f"未在 {folder} 找到 {name}.zip，请核对浏览器下载目录")


def default_dir():
    config = state_root() / "download-dir.txt"
    return Path(os.environ.get("TB_DOWNLOAD_DIR") or
                (config.read_text(encoding="utf-8-sig").strip() if config.exists() else "") or
                Path.home() / "Downloads")


def register(sub, platform):
    def dispatch(args):
        try:
            if getattr(args, "archive", None):
                from .report_files import archive
                archive(Path("."), args.archive, "2000-01-01至2000-01-01", "test")
                if args.out:
                    raise TbError("归档请用 --save-dir")
            if getattr(args, "wait", 0) < 0:
                raise TbError("等待时间不能为负")
            if getattr(args, "out", None) and args.out.exists():
                raise TbError("输出文件已存在，未覆盖")
            if hasattr(args, "download_dir") and not args.status_only and not args.download_dir.is_dir():
                raise TbError("请用 --download-dir 指定浏览器实际下载目录")
            print(json.dumps(run(args, platform), ensure_ascii=False))
        except (OSError, ValueError, BridgeError) as exc:
            raise TbError(f"官方报表处理失败：{exc}") from exc

    def command(name, mode, help_text):
        p = sub.add_parser(name, help=help_text, description=help_text)
        p.set_defaults(mode=mode, func=dispatch, official=dispatch, name=None)
        return p

    def destination(p):
        group = p.add_mutually_exclusive_group()
        group.add_argument("--save-dir", type=Path, help="自定义保存目录，自动创建，默认使用 TB_REPORT_DIR")
        group.add_argument("--out", type=Path, help="指定完整文件路径，不覆盖已有文件")

    if platform.name == "dmp":
        destination(command("download", "audience", "下载人群报表原件，使用页面默认周期"))
        return
    command("download-tasks", "tasks", "查询下载管理指定页").add_argument("--page", type=int, default=1)
    for mode in ("create", "history"):
        if mode == "create":
            p = command("download", mode, "按页面默认筛选创建官方任务，等待生成并下载")
            p.add_argument("report", choices=TYPES + ["all"])
        else:
            p = command("download-history", mode, "等待并下载指定名称的历史任务")
            p.add_argument("--name", required=True)
            p.add_argument("--page", type=int, default=1)
        p.add_argument("--wait", type=int, default=180, help="生成等待秒数")
        p.add_argument("--status-only", action="store_true", help="等待生成后仅显示状态")
        p.add_argument("--archive", metavar="店铺目录名")
        p.add_argument("--skip-existing", action="store_true")
        p.add_argument("--extract", action="store_true")
        p.add_argument("--xlsx", action="store_true")
        p.add_argument("--retries", type=int, choices=range(4), default=2)
        destination(p)
        p.add_argument("--download-dir", type=Path, default=default_dir(),
                       help="浏览器保存文件的实际目录")
