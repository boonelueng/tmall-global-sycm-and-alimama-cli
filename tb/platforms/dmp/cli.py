"""查询已关注的竞争店铺和竞争商品。"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from ...core.errors import TbError
from ...core.transport import make_client
from .audience import CROWDS, GROUPS, assets, peer_exchange, portrait, transfer
from . import compare
from .growth import growth
from .market import opportunity
from .platform import DMP

AUDIENCE = {"audience-assets": assets, "audience-portrait": portrait, "audience-transfer": transfer,
            "peer-exchange": peer_exchange}


def intersection(client, args):
    raise TbError("平台未开放：达摩盘当前只能读取已创建并同步的人群，未提供交集结果读取接口。",
                  stage="平台能力检查")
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


def monitored(client, args, dates):
    kind = KINDS[args.kind][0]
    query = dict(bizCode="dmp", competitionType=kind, **dates)
    data = client.get("competition", MONITOR, dict(query, page=args.page, pageSize=args.page_size))
    if not isinstance(data, dict) or not isinstance(data.get("list"), list) or not isinstance(data.get("pager"), dict):
        raise TbError("达摩盘没有返回竞争榜单和分页信息。", endpoint=MONITOR, stage="数据检查")
    return data, query


def monitor(client, args, dates):
    _, id_key, name_key = KINDS[args.kind]
    data, query = monitored(client, args, dates)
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


def channel_metrics(row, own, competitor):
    output = {k: row[k] for k in ("channelId", "channelName", "channelType") if k in row}
    for key in ("click", "clickRate", "alipayCnt1d", "cartRate1d", "alipayConversion1d", "roi1d",
                "cartRate", "alipayConversion", "alipayCnt"):
        values = (row.get(key) or {}).get("competitorList") or []
        if not values:
            continue
        output[key] = []
        for value in values:
            identity = str(value.get("competitorId"))
            side = "own" if identity == str(own) else "competitor" if identity == str(competitor) else "unknown"
            fields = ("base", "basePeriod", "growthRate", "growthRateTrend", "intervalMin", "intervalMax",
                      "intervalText", "compareText", "drawValue")
            output[key].append(dict(side=side, **{k: value[k] for k in fields if k in value}))
    if row.get("subChannels"):
        output["subChannels"] = [channel_metrics(sub, own, competitor) for sub in row["subChannels"]]
    return output


def competition_channels(client, args, dates):
    kind, id_key, name_key = KINDS[args.kind]
    data, query = monitored(client, args, dates)
    result = {"kind": args.kind, "periods": dates, "pager": data["pager"], "rows": [],
              "metric": "共同点击占比以本店或本品为分母。渠道指标使用广告域归因，竞对区间保留原值。"}
    for record in data["list"]:
        entity, rival = record.get("entityInfo") or {}, record.get("competitorInfo") or {}
        ref = "token" if args.kind == "shop" else "item_id"
        own, competitor = entity.get(ref), rival.get(ref)
        if not own or not competitor or not str(record.get("id", "")).isdigit():
            raise TbError("该关注记录缺少查询所需的对比对象，请检查达摩盘的已关注列表。")
        row = {"own_id": entity.get(id_key), "own_name": entity.get(name_key),
               "competitor_id": rival.get(id_key), "competitor_name": rival.get(name_key) or record.get("competitorName")}
        metrics = client.get("competition", INDICATOR, dict(query, id=record["id"]))
        overlap = metrics.get("intersectionUv") or {}
        row["shared_clicks"] = {"visitors": overlap.get("clickUv"), "share": overlap.get("rate")}
        row["competitor_budget_trend"] = (metrics.get("dayCost") or {}).get("competitorRate")
        body = dict(competitionType=str(kind), competitorIds=[competitor], **dates)
        for endpoint, field in (("indicator", "channels"), ("paid_free/structural", "traffic"),
                                ("investor/structural", "investment")):
            params = dict(body)
            if endpoint == "indicator":
                params.update(attributionScale="2", attributionMode=1)
                if kind == 2:
                    params["entityId"] = own
            path = "/api/competition/analysis/flow/" + endpoint
            payload = client.post("competition", path, params, params={"bizCode": "dmp"})
            records = payload.get("list") if isinstance(payload, dict) else None
            if not isinstance(records, list):
                raise TbError("达摩盘未返回竞争渠道数据。", endpoint=path, stage="数据检查")
            if field == "channels":
                row[field] = [channel_metrics(r, own, competitor) for r in records]
            else:
                keys = ("channelId", "channelName", "clickRate", "costRate", "rateValue")
                row[field] = [{k: r[k] for k in keys if k in r} for r in records]
        result["rows"].append(row)
    return result


def competition_options(command, page_size):
    command.add_argument("--kind", choices=KINDS, default="shop")
    command.add_argument("--date", type=date.fromisoformat, help="分析起始日，默认最近 7 个完整日")
    command.add_argument("--end-date", type=date.fromisoformat, help="分析结束日，默认昨天")
    command.add_argument("--compare-start", type=date.fromisoformat)
    command.add_argument("--compare-end", type=date.fromisoformat)
    command.add_argument("--page", type=int, default=1)
    command.add_argument("--page-size", type=int, default=page_size, choices=range(1, 21), metavar="1-20")
    command.add_argument("--out", type=Path, help="将 JSON 写入指定文件")


METHODS = {"bidding": "广告竞价", "star": "行业明星", "keyword": "关键词", "niche": "细分市场"}


def detect(client, args):
    product = args.item_id is not None
    query = dict(bizCode="dmp", competitionType=2 if product else 1,
                 competitionInstanceId=1 if product else 3, period=30)
    if product:
        if not 0 < args.item_id < 2**53:
            raise TbError("请提供有效的本店商品 ID。")
        query["entityId"] = args.item_id
    data = client.get("competition", "/api/competition/detection", query)
    records = data.get("all") if isinstance(data, dict) else None
    if not isinstance(records, list):
        raise TbError("达摩盘没有返回竞争探测列表。", stage="数据检查")
    rows = []
    for record in records:
        method = record.get("recallMethod")
        followed = record.get("attentionStatus")
        if args.method and method != args.method:
            continue
        if args.unfollowed and followed is not False:
            continue
        info = record.get("competitorInfo") or {}
        fields = ("shop_id", "shop_name", "item_id", "item_name", "item_pic_url", "full_pic_url")
        row = {k: info[k] for k in fields if k in info}
        row.update(name=record.get("competitorName"), method=method, method_name=METHODS.get(method, method),
                   score=record.get("competitiveScore"), reason=record.get("recReason"), followed=followed)
        rows.append(row)
    return {"kind": "item" if product else "shop", "item_id": args.item_id, "days": 30,
            "total": len(records), "matched": len(rows), "rows": rows[:args.limit]}


def build_parser():
    parser = argparse.ArgumentParser(prog="tb dmp", description="达摩盘只读竞争分析")
    sub = parser.add_subparsers(dest="command", required=True)
    doctor = sub.add_parser("doctor", help="验证登录和竞争店铺查询")
    doctor.set_defaults(kind="shop", date=None, end_date=None, compare_start=None, compare_end=None,
                        page=1, page_size=1, metrics=False)
    for name, desc in (("growth-path", "打爆路径、分阶段推广策略及关键词对比"),
                       ("compete-report", "竞品深度报告，含关键指标、阶段、场景及关键词")):
        route = sub.add_parser(name, help=desc)
        route.add_argument("--item-id", type=int, required=True, help="本店商品 ID")
        route.add_argument("--reference-id", type=int, help="列表中的参考成功品 ID，默认第一个")
        route.add_argument("--stage", type=int, help="成长阶段编号，默认首个")
        route.add_argument("--end-date", type=date.fromisoformat, help="截止日，默认昨天，向前回溯30天")
        route.add_argument("--out", type=Path, help="保存 JSON，竞品报告另支持 .html 或 .xlsx")
    market = sub.add_parser("market-opportunity", help="近7天市场概况、属性价格带、类目高潜和本店优势赛道")
    market.add_argument("--cate-id", type=int, required=True, help="达摩盘分析类目 ID")
    market.add_argument("--property-id", type=int, help="可选属性编号，默认首个")
    market.add_argument("--end-date", type=date.fromisoformat, help="默认平台最新可查日")
    market.add_argument("--out", type=Path, help="保存 JSON")
    discovery = sub.add_parser("competition-detect", help="近30天推荐竞店，指定本店商品后查询推荐竞品")
    discovery.add_argument("--item-id", type=int, help="本店商品 ID，省略时查询店铺")
    discovery.add_argument("--method", choices=METHODS, help="广告竞价、行业明星、关键词或细分市场")
    discovery.add_argument("--unfollowed", action="store_true", help="仅列出明确未关注的对象")
    discovery.add_argument("--limit", type=int, choices=range(1, 1001), metavar="1-1000")
    discovery.add_argument("--out", type=Path, help="保存为 JSON")
    command = sub.add_parser("competition-monitor", help="查询已关注竞争店铺或竞争商品")
    competition_options(command, 5)
    command.add_argument("--metrics", action="store_true", help="逐条读取竞争控比等指标")
    channels = sub.add_parser("competition-channels", help="已关注竞店或竞品的共同点击、渠道和投资结构")
    competition_options(channels, 1)
    asset = sub.add_parser("audience-assets", help="店铺人群资产总览、趋势、流转和渠道新增")
    asset.add_argument("--date", type=date.fromisoformat)
    asset.add_argument("--end-date", type=date.fromisoformat, help="默认平台最新可用日期")
    asset.add_argument("--out", type=Path, help="将 JSON 写入指定文件")
    for name, desc in (("audience-transfer", "近 30 天六种起始人群的去向、人数和同行比率"),
                       ("peer-exchange", "近 30 天同主营类目竞店人群流入和流出榜")):
        flow = sub.add_parser(name, help=desc)
        flow.add_argument("--end-date", type=date.fromisoformat, help="默认平台最新可用日期")
        flow.add_argument("--out", type=Path, help="保存为 JSON")
    profile = sub.add_parser("audience-portrait", help="老客、新客和潜客的画像与覆盖")
    profile.add_argument("--crowd", choices=CROWDS, default="old", help="old 老客，new 新客，potential 潜客")
    profile.add_argument("--group", choices=GROUPS, default="user")
    profile.add_argument("--tag-id", type=int, action="append", help="指定标签，可重复；默认使用本组看板标签")
    profile.add_argument("--compare-all", action="store_true", help="附同标签的全网分布")
    profile.add_argument("--out", type=Path, help="将 JSON 写入指定文件")
    overlap = sub.add_parser("audience-intersection", help="读取已创建的人群交集结果")
    overlap.add_argument("--out", type=Path, help="保存为 JSON")
    from ...core import official
    official.register(sub, DMP)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "page", 1) < 1:
        parser.error("--page 必须至少为 1")
    try:
        if hasattr(args, "official"):
            args.official(args)
            return 0
        if args.command == "compete-report":
            result = compare.report(make_client(DMP), args)
            if args.out and args.out.suffix.lower() in (".html", ".xlsx"):
                compare.export(result, args.out)
                print(f"已写入 {args.out}。")
                return 0
        elif args.command == "growth-path":
            result = growth(make_client(DMP), args)
        elif args.command == "market-opportunity":
            result = opportunity(make_client(DMP), args)
        elif args.command == "competition-detect":
            result = detect(make_client(DMP), args)
        elif args.command in AUDIENCE:
            result = AUDIENCE[args.command](make_client(DMP), args)
        elif args.command == "audience-intersection":
            result = intersection(make_client(DMP), args)
        else:
            dates = periods(args)
            fetch = competition_channels if args.command == "competition-channels" else monitor
            result = fetch(make_client(DMP), args, dates)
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
        if "HTTP 500" in str(exc):
            print("达摩盘会话失效也可能返回 500。请用 --account 指定取数桥已保存的账号后重试，仍失败再检查平台。", file=sys.stderr)
        return exc.exit_code if isinstance(exc, TbError) else 1
    return 0
