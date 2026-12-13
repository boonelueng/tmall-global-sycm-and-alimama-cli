"""查询已关注的竞争店铺和竞争商品。"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from ...core.errors import TbError
from ...core.transport import make_client
from .audience import CROWDS, GROUPS, assets, portrait
from .platform import DMP

MONITOR = "/api/competition/monitor/list"
INDICATOR = "/api/competition/monitor/indicator"
KINDS = {"shop": (1, "shop_id", "shop_name"), "item": (2, "item_id", "item_name")}


def periods(args):
    today = datetime.now(timezone(timedelta(hours=8))).date()
    end = args.end_date or today - timedelta(days=1)
    start = args.date or end - timedelta(days=6)
    if end >= today or start > end:
        raise TbError("分析周期须使用已结束的日期，且起始日不能晚于结束日。")
    span = end - start
    peer_end = args.compare_end or start - timedelta(days=1)
    peer_start = args.compare_start or peer_end - span
    if peer_end - peer_start != span or peer_end >= start:
        raise TbError("对比周期须早于分析周期，且天数必须相同。")
    return dict(beginDate=start.isoformat(), endDate=end.isoformat(),
                peerBeginDate=peer_start.isoformat(), peerEndDate=peer_end.isoformat())


def monitor(client, args, dates):
    kind, id_key, name_key = KINDS[args.kind]
    query = dict(bizCode="dmp", competitionType=kind, **dates)
    data = client.get("competition", MONITOR, dict(query, page=args.page, pageSize=args.page_size))
    if not isinstance(data, dict) or not isinstance(data.get("list"), list) or not isinstance(data.get("pager"), dict):
        raise TbError("达摩盘没有返回竞争榜单和分页信息。", endpoint=MONITOR, stage="数据检查")
    rows = []
    for record in data["list"]:
        entity, competitor = record.get("entityInfo") or {}, record.get("competitorInfo") or {}
        row = {"id": record.get("id"), "own_id": entity.get(id_key), "own_name": entity.get(name_key),
               "competitor_id": competitor.get(id_key),
               "competitor_name": competitor.get(name_key) or record.get("competitorName"),
               "competitor_status": competitor.get("status")}
        if args.metrics and str(row["id"]).isdigit():
            row["metrics"] = client.get("competition", INDICATOR, dict(query, id=row["id"]))
        rows.append(row)
    return {"kind": args.kind, "periods": dates, "pager": data["pager"], "rows": rows}


def build_parser():
    parser = argparse.ArgumentParser(prog="tb dmp", description="达摩盘只读竞争分析")
    sub = parser.add_subparsers(dest="command", required=True)
    doctor = sub.add_parser("doctor", help="验证登录和竞争店铺查询")
    doctor.set_defaults(kind="shop", date=None, end_date=None, compare_start=None, compare_end=None,
                        page=1, page_size=1, metrics=False)
    command = sub.add_parser("competition-monitor", help="查询已关注竞争店铺或竞争商品")
    command.add_argument("--kind", choices=KINDS, default="shop")
    command.add_argument("--date", type=date.fromisoformat, help="分析起始日，默认最近 7 个完整日")
    command.add_argument("--end-date", type=date.fromisoformat, help="分析结束日，默认昨天")
    command.add_argument("--compare-start", type=date.fromisoformat)
    command.add_argument("--compare-end", type=date.fromisoformat)
    command.add_argument("--page", type=int, default=1)
    command.add_argument("--page-size", type=int, default=5, choices=range(1, 21), metavar="1-20")
    command.add_argument("--metrics", action="store_true", help="逐条读取竞争控比等指标")
    command.add_argument("--out", type=Path, help="将 JSON 写入指定文件")
    asset = sub.add_parser("audience-assets", help="店铺人群资产总览、趋势、流转和渠道新增")
    asset.add_argument("--date", type=date.fromisoformat)
    asset.add_argument("--end-date", type=date.fromisoformat, help="默认平台最新可用日期")
    asset.add_argument("--out", type=Path, help="将 JSON 写入指定文件")
    profile = sub.add_parser("audience-portrait", help="老客、新客和潜客的画像与覆盖")
    profile.add_argument("--crowd", choices=CROWDS, default="old", help="old 老客，new 新客，potential 潜客")
    profile.add_argument("--group", choices=GROUPS, default="user")
    profile.add_argument("--tag-id", type=int, action="append", help="指定标签，可重复；默认使用本组看板标签")
    profile.add_argument("--compare-all", action="store_true", help="附同标签的全网分布")
    profile.add_argument("--out", type=Path, help="将 JSON 写入指定文件")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "page", 1) < 1:
        parser.error("--page 必须至少为 1")
    try:
        if args.command in ("audience-assets", "audience-portrait"):
            result = (assets if args.command == "audience-assets" else portrait)(make_client(DMP), args)
        else:
            dates = periods(args)
            result = monitor(make_client(DMP), args, dates)
        if args.command == "doctor":
            print(f"达摩盘已连通，已关注竞争店铺共 {result['pager'].get('total', '未知')} 条。")
        else:
            output = json.dumps(result, ensure_ascii=False, indent=2)
            if args.out:
                args.out.write_text(output + "\n", encoding="utf-8")
                print(f"已写入 {args.out}。")
            else:
                print(output)
    except (TbError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0
