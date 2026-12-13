"""扫描工作目录、暂存区或 pre-push 传入的提交。只报位置和类型。"""
import argparse
import io
from pathlib import Path
import re
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MAX_SIZE = 8 * 1024 * 1024
BLOCKED = re.compile(r"(?i)(^|/)(?:\.runtime|\.taobao-cli|\.python-packages|exports|data|portraits|reports|cookies?|profiles?)/"
                     r"|(^|/)(?:\.env(?:\..*)?|\.privacy-words|id_rsa|id_ed25519|cookies?\.json|out-.*\.json)$"
                     r"|\.(?:xlsx?|csv|har|pem|key|pfx|sqlite3?|log|jsonl|7z|rar|tar|gz)$")
RULES = {
    "密钥特征": re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|(?:sk-|gh[pousr]_|github_pat_|AKIA)[A-Za-z0-9_-]{16,}"),
    "登录凭据": re.compile(r"(?i)(?:\b(?:api[_-]?key|access[_-]?key(?:id|secret)?|secret|password|passwd|token|"
                        r"access[_-]?token|authorization|cookie|cookie2|_tb_token_|_m_h5_tk|sessionid|account|username)\b|密码|账号|店铺名)"
                        r"""["']?\s*[:=]\s*["'](?![<{?$*]|示例|redacted|TB_ACCOUNT["'])[^"'\r\n]{1,}["']"""
                        r"|(?:https?://[^/\s:@]+:[^/\s@]+@)|\bBearer\s+[a-z0-9._~-]{10,}"
                        r"|\b(?:cookie2|_tb_token_|_m_h5_tk|api[_-]?key|password|passwd|access_token|secret|token|sessionid)"
                        r"\s*=\s*(?!cookies?\.get\(|_m_h5_tk\b)[\w/+.-]{6,}(?=[\s;&,]|$)"),
    "疑似店铺名": re.compile(r"[\u4e00-\u9fffA-Za-z0-9]{2,}(?:旗舰店|专营店|专卖店)"),
    "长编号或手机号": re.compile(r"(?<![0-9.])(?:[0-9]{12,}|1[3-9]\d{9})(?![0-9])"),
    "客户明细": re.compile(r'''(?i)["'](?:buyerNick|psnNickName|dataId|userNickFrom|orderId|tradeId|sellerId|itemId)["']\s*:\s*["'][^<{*"']{3,}["']'''),
}
# 仓库原有的演示编号和 statDate 毫秒时间戳，仅在对应文档内豁免。
EXAMPLES = {"references/item-report-guide.md": "100" + "000000002",
            "tb/platforms/sycm/cli.py": "1785" + "945600000",
            "tb/core/mtop.py": "1700" + "000000000"}


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE).stdout


def hits(text, words, path=""):
    if any(word in text.casefold() for word in words):
        yield "本机敏感词"
    for kind, rule in RULES.items():
        if any(m.group() != EXAMPLES.get(path) for m in rule.finditer(text)):
            yield kind


def scan(path, raw, words, depth=0):
    sensitive = list(hits(path, words))
    label = "（文件名已隐藏）" if sensitive else path
    if sensitive:
        yield f"{label} 文件名含敏感信息"
    if BLOCKED.search(path):
        yield f"{label} 隐私文件或运行数据"
        return
    if len(raw) > MAX_SIZE:
        yield f"{label} 超过扫描大小限制"
        return
    if path.lower().endswith(".zip") or raw.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                if depth or sum(i.file_size for i in archive.infolist()) > MAX_SIZE:
                    yield f"{label} 压缩包过大或含嵌套压缩包"
                    return
                for info in archive.infolist():
                    if not info.is_dir():
                        yield from scan(label + "!/" + info.filename, archive.read(info), words, depth+1)
        except (zipfile.BadZipFile, RuntimeError, OSError, NotImplementedError):
            yield f"{label} 压缩包无法检查"
        return
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16", errors="replace")
    elif b"\0" in raw:
        if not raw.startswith((b"\x89PNG", b"\xff\xd8\xff", b"GIF8")):
            yield f"{label} 无法检查的二进制文件"
        return
    else:
        text = raw.decode("utf-8-sig", errors="replace")
    for i, line in enumerate(text.splitlines(), 1):
        for kind in hits(line, words, path):
            yield f"{label}:{i} {kind}"


def entries(revision):
    output = git("ls-files", "-sz") if revision == ":" else git("ls-tree", "-rz", revision)
    for record in output.split(b"\0"):
        if record:
            meta, name = record.split(b"\t", 1)
            parts = meta.split()
            oid = parts[1] if revision == ":" else parts[2]
            yield name.decode("utf8"), oid.decode("ascii")


def outgoing(lines, remote):
    commits = set()
    for line in lines:
        _, local, _, old = line.split()
        if not all(re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", x) for x in (local, old)):
            raise ValueError("推送记录格式错误")
        if not local.strip("0"):
            continue
        args = [local]
        if old.strip("0") and subprocess.run(["git", "cat-file", "-e", old], cwd=ROOT,
                                              stderr=subprocess.DEVNULL).returncode == 0:
            args.append("^"+old)
        elif remote and re.fullmatch(r"[\w.-]+", remote):
            args += ["--not", "--remotes="+remote]
        commits.add(git("rev-parse", local+"^{commit}").strip().decode())
        commits.update(git("rev-list", *args).decode().splitlines())
    return sorted(commits)


def blobs(revisions):
    seen = set()
    with subprocess.Popen(["git", "cat-file", "--batch"], cwd=ROOT, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as proc:
        try:
            for rev in revisions:
                if rev != ":":
                    yield rev[:8]+" 提交说明", git("show", "-s", "--format=%B", rev), ""
                for name, oid in entries(rev):
                    if (name, oid) in seen:
                        continue
                    seen.add((name, oid))
                    proc.stdin.write((oid+"\n").encode())
                    proc.stdin.flush()
                    header = proc.stdout.readline().split()
                    if len(header) != 3 or header[1] != b"blob":
                        raise ValueError("无法读取 Git 文件")
                    size = int(header[2])
                    if size > MAX_SIZE:
                        raise ValueError("文件超过扫描上限")
                    raw = proc.stdout.read(size)
                    if proc.stdout.read(1) != b"\n":
                        raise ValueError("读取不完整")
                    yield name, raw, rev[:8]+" " if rev != ":" else ""
        finally:
            proc.stdin.close()
            proc.stdout.close()


def working():
    for name in git("ls-files", "-z", "--cached", "--others", "--exclude-standard").decode().split("\0"):
        if not name:
            continue
        file = ROOT / name
        if file.is_symlink():
            yield name, str(file.readlink()).encode(), ""
        elif file.is_file():
            if file.stat().st_size > MAX_SIZE:
                raise ValueError("文件超过扫描上限")
            yield name, file.read_bytes(), ""


def main(argv=None):
    p = argparse.ArgumentParser(prog="tb privacy", description="检查敏感内容，不打印命中原文")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--staged", action="store_true", help="检查完整暂存快照")
    g.add_argument("--pre-push", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--remote", default="")
    args = p.parse_args(argv)
    try:
        vocab = ROOT / ".runtime" / "privacy-words.txt"
        words = [s.strip().casefold() for s in vocab.read_text(encoding="utf-8-sig").splitlines()
                 if s.strip()] if vocab.is_file() else []
        if args.pre_push:
            files = blobs(outgoing(sys.stdin, args.remote))
        elif args.staged:
            files = blobs([":"])
        else:
            files = working()
        count = problems = 0
        for path, raw, prefix in files:
            count += 1
            for problem in scan(path, raw, words):
                problems += 1
                if problems <= 40:
                    print(prefix+problem)
        print(f"扫描 {count} 项，疑似风险 {problems} 处。自定义词表" + ("已启用。" if words else "未配置。"))
        return int(bool(problems))
    except (ValueError, OSError, subprocess.SubprocessError):
        print("隐私扫描未完成，请检查 Git 对象、文件编码与大小（单文件上限 8 MiB）。", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
