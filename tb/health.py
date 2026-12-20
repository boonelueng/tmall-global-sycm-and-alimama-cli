"""五平台只读体检。只保存状态、耗时和归类后的原因，不记录原始响应。"""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from .core import modules
from .core.paths import state_root
from .platforms import PLATFORMS

CASES = json.loads(Path(__file__).with_name("health_cases.json").read_text(encoding="utf8"))
SPECIAL = {
    "audience-intersection": "平台未开放时只返回能力说明，不执行取数",
    "download": "下载文件或创建任务，仅按需执行",
    "download-history": "下载指定历史文件，仅按需执行",
    "api": "通用接口需要人工确认路径",
    "excel": "会创建平台下载任务",
    "item-report": "单品报告需要另行生成",
    "chat-report": "离线报告由回归测试验证",
    "fetch-recent": "默认不读取聊天正文",
    "detail": "默认不读取聊天正文",
}
COLLECTIONS = ("dataSource", "rows", "list", "records", "items", "orders", "reviews", "questions",
               "resultList", "units", "crowds", "levels", "keywords", "topics", "events", "channels", "sessions",
               "daily", "ranking", "last_click", "transfers")


def catalog(platform):
    parser = importlib.import_module(PLATFORMS[platform]).build_parser()
    return next(a.choices for a in parser._actions if isinstance(a, argparse._SubParsersAction))


def sample(platform, name, parser, hints):
    if name not in CASES[platform]:
        return [], "新增命令待确认取数范围"
    if name in SPECIAL:
        return [], SPECIAL[name]
    options = parser._option_string_actions
    args = ["--raw"] if "--raw" in options else []
    if (platform == "sycm" and hints.get("sycm_date") and "--date" in options
            and name not in {"item-relate", "item-content", "home-table", "macro-monitor",
                             "problem-alarm", "live-guide-overview", "live-guide-trend"}):
        args += ["--date", hints["sycm_date"]]
    if "--limit" in options:
        args += ["--limit", "3"]
    if "--page-size" in options:
        args += ["--page-size", "1" if name == "competition-channels" else "3"]
    if "--max-pages" in options:
        args += ["--max-pages", "1"]
    if name in ("item-search", "insight-keyword-traffic", "insight-keyword-history", "search"):
        word = hints.get("keyword") or (hints.get("item_id") if name == "item-search" else None)
        if not word:
            return [], "缺少 --keyword"
        args += [word]
    for key in ("item-id", "cate-id", "campaign"):
        if key == "item-id" and name == "competition-detect" and not hints.get("item_id"):
            continue
        if key == "item-id" and name == "insight-competitors":
            continue  # 采用所选类目的榜首，其他模块取到的商品可能属于不同类目
        if "--"+key in options and not (platform == "qianniu" and name == "item-list"):
            value = hints.get(key.replace("-", "_"))
            if name == "market-rank" and key == "cate-id":
                value = hints.get("market_cate_id") or value
            if not value:
                return [], "缺少 --"+key
            args += ["--"+key, value]
    return args, ""


def measure(value):
    """优先识别列表及其包装层。指标为零也属于有效数据。"""
    if isinstance(value, list):
        return len(value)
    if isinstance(value, dict):
        if not value:
            return 0
        if "products" in value and "topic_counts" in value:
            return sum(len(p.get("questions", [])) for p in value["products"])
        if "overview" in value and "detail" in value and value.get("has_data") is False:
            return 0
        if "inflow" in value and "outflow" in value and "items" not in value:
            return len(value["inflow"]) + len(value["outflow"])
        for key in COLLECTIONS:
            if isinstance(value.get(key), list):
                return len(value[key])
        for key in ("data", "result"):
            if key in value and isinstance(value[key], (dict, list, type(None))):
                return measure(value[key])
        if value.get("count") == 0 or value.get("total") == 0 or value.get("records") == 0:
            return 0
        if all(v is None or v == [] or v == {} for v in value.values()):
            return 0
    elif value is None or value == "":
        return 0
    return None


def reason(text):
    for pattern, label, stop in (
        ("请重新登录|未登录|登录失效|登录过期|登录检查|登录状态|没有 _tb_token_|切换账号失败|无法切换|没有连上|连接插件|账号发生|店铺不一致", "账号、登录或取数桥异常，请检查 doctor", "platform"),
        ("风控|验证码|滑块|操作过于频繁|异常请求", "平台要求验证或限制频率", "all"),
        ("超时|Timeout|timed out", "取数超时", ""),
        ("权限|无权|未订购|403", "权限不足或服务未开通", ""),
        ("日期|时间范围|1003", "日期范围不适用", ""),
        ("参数|usage:|invalid choice", "参数不适用", ""),
        ("未返回|数据检查|响应非|非 JSON", "缺少预期数据或格式不符", ""),
        ("网络|网关|连接被关闭", "网络或网关异常", ""),
    ):
        if re.search(pattern, text, re.I):
            return label, stop
    match = re.search(r"(?:errorCode=|HTTP |code=)([0-9]{3,6})\b", text)
    return "平台或命令执行失败" + (" "+match[0] if match else "，请查看本机运行日志"), ""


def probe(platform, name, args, hints, timeout):
    try:
        r = subprocess.run([sys.executable, "-m", "tb", platform, name, *args],
                           stdin=subprocess.DEVNULL, capture_output=True, encoding="utf8", errors="replace",
                           env={**os.environ, "PYTHONUTF8": "1"}, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "失败", "单项执行超时", ""
    if r.returncode or "查询失败" in r.stderr:
        message, stop = reason(r.stderr + "\n" + r.stdout)
        return "失败", message, "all" if r.returncode == 3 else stop
    if name == "doctor":
        return "正常", "连接检查通过", ""
    if name == "excel-tasks":
        return ("正常", "已返回任务", "") if r.stdout.strip() else ("空数据", "暂无导出任务", "")
    try:
        obj = json.loads(r.stdout)
    except ValueError:
        return "失败", "未得到可解析的 JSON", ""
    if platform == "sycm" and name == "item-list" and not hints.get("item_id"):
        data = obj.get("data") if isinstance(obj, dict) else obj
        rows = (data.get("dataSource") or data.get("list") or data.get("data")) if isinstance(data, dict) else data
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            item = row.get("item") or row
            if isinstance(item, dict):
                value = item.get("itemId") or row.get("itemId")
                number = str(value.get("value") if isinstance(value, dict) else value or "")
                if number.isascii() and number.isdigit():
                    hints["item_id"] = number
                    break
    if name in ("promo-wholesite", "promo-keyword", "promo-crowd") and isinstance(obj, dict) and not hints.get("campaign"):
        for row in (obj.get("data") or {}).get("list") or []:
            number = str(row.get("campaignId") or "")
            if number.isascii() and number.isdigit():
                hints["campaign"] = number
                break
    n = measure(obj)
    if n == 0:
        return "空数据", "返回空表或空值，请核对样本与日期", ""
    return "正常", (f"本次 {n} 条" if n is not None else "已返回指标"), ""


def save(rows, base, done=False, plan=False):
    summary = "，".join(f"{k} {n}" for k, n in Counter(r["状态"] for r in rows).items())
    title = "离线参数检查" if plan else "店铺工具在线体检"
    lines = ["# "+title+("（已结束）" if done else "（未完成）"), "", summary, "", "正常表示本次能读取，未核对指标数值。空数据需结合样本判断。",
             "", "| 平台 | 命令 | 状态 | 说明 | 秒 |", "|---|---|---|---|---:|"]
    lines += ["| " + " | ".join(map(str, r.values())) + " |" for r in rows]
    base.with_suffix(".md").write_text("\n".join(lines)+"\n", encoding="utf8")
    base.with_suffix(".json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf8")
    return summary


def main(argv):
    job = os.environ.pop("TB_HEALTH_JOB", "")
    try:
        return run(argv)
    except BaseException:
        if re.fullmatch("[a-f0-9]{32}", job):
            (state_root() / "health" / job / "failed").touch()
        raise


def run(argv):
    p = argparse.ArgumentParser(prog="tb health", description="按平台依次只读检查，默认检查所有已启用平台")
    p.add_argument("--platform", choices=PLATFORMS, action="append")
    p.add_argument("--plan", action="store_true", help="仅检查命令参数，不联网")
    p.add_argument("--quick", action="store_true", help="只做各平台连接检查")
    p.add_argument("--only", action="append", help="仅检查指定命令，可重复，自动先检查连接")
    p.add_argument("--keyword")
    p.add_argument("--market-cate-id", help="生意参谋市场排行用叶子类目，优先于 --cate-id")
    p.add_argument("--sycm-date", type=date.fromisoformat, help="生意参谋单日样本日期")
    for key in ("item-id", "cate-id", "campaign"):
        p.add_argument("--"+key)
    p.add_argument("--timeout", type=int, default=150, help="每个命令最多等待秒数")
    p.add_argument("--out-dir", type=Path, default=state_root() / "health")
    a = p.parse_args(argv)
    hints = vars(a).copy()
    if a.sycm_date:
        hints["sycm_date"] = a.sycm_date.isoformat()
    for k in ("item_id", "cate_id", "market_cate_id", "campaign"):
        if hints[k] is not None and not re.fullmatch("[1-9][0-9]*", hints[k]):
            p.error(k+" 必须为正整数")
    if a.keyword is not None and (not a.keyword.strip() or a.keyword.startswith("-")):
        p.error("请提供有效关键词")
    if a.timeout < 1 or (a.quick and a.only):
        p.error("超时时间须为正数，--quick 和 --only 不能同时使用")
    enabled = modules.enabled()
    platforms = list(dict.fromkeys(a.platform or enabled))
    if not platforms or set(platforms)-set(enabled):
        p.error("请选择已启用平台")
    parsers = {s: catalog(s) for s in platforms}
    if set(a.only or []) - set().union(*parsers.values()):
        p.error("指定平台没有这个命令")
    a.out_dir.mkdir(parents=True, exist_ok=True)
    base = a.out_dir / datetime.now().strftime("health-%Y%m%d-%H%M%S-%f")
    print("报告", base.with_suffix(".md"), flush=True)
    rows = []
    halt = ""
    for platform, commands in parsers.items():
        blocked = ""
        for name in sorted(commands, key=lambda c: 0 if c=="doctor" else 1 if c=="item-list" else 2):
            if name != "doctor" and (a.quick or (a.only and name not in a.only)):
                continue
            start = time.monotonic()
            args, skip = sample(platform, name, commands[name], hints)
            status, note = "未测试", halt or blocked or skip
            if not note:
                try:
                    commands[name].parse_args(args)
                    if a.plan:
                        status, note = "待实测", "参数检查通过"
                    else:
                        status, note, stop = probe(platform, name, args, hints, a.timeout)
                        if platform == "sycm" and name == "item-list" and status == "空数据" and not a.sycm_date:
                            # 保留昨天空表的判断。前一天若有商品，用来验证剩余的单日查询。
                            earlier = (date.today() - timedelta(days=2)).isoformat()
                            check, detail, stop = probe(platform, name, args + ["--date", earlier], hints, a.timeout)
                            note = f"昨日为空，{earlier} 复核{check}（{detail}）"
                            if check == "正常":
                                hints["sycm_date"] = earlier
                            elif check == "失败":
                                status = "失败"
                        elif "--date" in args:
                            note = args[args.index("--date")+1]+" "+note
                        if stop == "all":
                            halt = "遇到平台验证，已停止后续请求"
                        if stop or (name == "doctor" and status == "失败"):
                            blocked = "当前平台检查未通过，已停止后续请求"
                except (SystemExit, Exception) as exc:
                    status, note = "失败", "本地检查异常 "+type(exc).__name__
                    if name == "doctor":
                        blocked = "连接检查异常"
            rows.append({"平台": platform, "命令": name, "状态": status, "说明": note,
                         "秒": round(time.monotonic()-start, 1)})
            print(platform, name, status, note, flush=True)
            save(rows, base, plan=a.plan)
    print(save(rows, base, done=True, plan=a.plan))
    return int(any(r["状态"] == "失败" for r in rows))
