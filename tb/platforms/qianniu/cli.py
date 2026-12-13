"""千牛店铺、售后、商品和物流数据。"""
import argparse
import json
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from ...core.errors import TbError
from ...core.transport import make_client
from .platform import QIANNIU, REFUND_PREFIX

COMMANDS = {
    "shop-info": ("查询店铺信息", "mtop.taobao.jdy.resource.shop.info.get"),
    "notice-all": ("查询千牛公告", "mtop.taobao.ow.resource.notice.all"),
    "refund-overview": ("查询售后概况指标", REFUND_PREFIX + "indecator"),
    "refund-list": ("查询一页售后单", REFUND_PREFIX + "disputelistv2"),
    "item-list": ("查询出售中或仓库中的商品", "mtop.tmall.sell.pc.manage.async"),
}

LOGISTICS = {
    "logistics-performance": ("物流履约指标", "/data/lg/rule/performance/stat"),
    "logistics-carriers": ("承运商物流明细", "/data/lg/rule/performance/detail/lgcompany"),
    "logistics-diagnosis": ("物流诊断概览", "/data/lg/rule/diagnosis/dcrd/overview"),
    "logistics-violations": ("物流违规汇总", "/data/lg/rule/violation/ana/stat"),
    "logistics-exception-summary": ("包裹停滞异常汇总", "/data/lg/rule/performance/stat"),
}

BEIJING = timezone(timedelta(hours=8))


def refund_params(args):
    today = datetime.now(BEIJING).date()
    end = args.end_date or today
    start = args.date or end - timedelta(days=6)
    if start > end or end > today or args.page < 1:
        raise TbError("售后查询日期须按顺序填写且不能晚于今天，页码至少为 1。")
    start_ms = int(datetime.combine(start, time.min, BEIJING).timestamp() * 1000)
    end_ms = int(datetime.combine(end, time(23, 59, 59), BEIJING).timestamp() * 1000)
    options = {"subPageGray": "0", "isQnNew": True, "isHideNick": True, "refundStatusSelect": '["-1"]',
               "applyDatetimePickerStartTime": str(start_ms), "applyDatetimePickerEndTime": str(end_ms),
               "pageNo": args.page}
    return {"params": json.dumps(options, separators=(",", ":"))}


def item_params(status, page):
    query = {"tab": status, "pagination": {"current": page, "pageSize": 20},
             "filtertab": "", "filter": {}, "table": {}}
    return {"url": "/tmall/manager/table.htm", "jsonBody": json.dumps(query, separators=(",", ":"))}


def item_result(payload, status):
    try:
        result = json.loads(payload["result"])
        if result["success"] is not True:
            raise ValueError("商品查询未成功")
        data = result["data"]
        pagination = data["pagination"]
        items = data["table"]["dataSource"]
        if not isinstance(items, list):
            raise TypeError("缺少商品列表")
    except (KeyError, TypeError, ValueError) as exc:
        raise TbError("千牛未返回有效的商品列表。", stage="数据检查") from exc
    rows = []
    for item in items:
        descriptions = (item.get("itemDesc") or {}).get("desc") or []
        title = next((part.get("text") for part in descriptions if part.get("uiType") == "link"), None)
        rows.append({
            "item_id": item["itemId"],
            "title": title,
            "category_id": item.get("catId"),
            "price": (item.get("managerPrice") or {}).get("currentPrice"),
            "stock": (item.get("managerQuantityNew") or {}).get("text"),
            "sold": item.get("soldQuantity_m"),
            "monthly_sold": (item.get("monthlySoldQuantity") or {}).get("value"),
            "listed_at": (item.get("upShelfDate_m") or {}).get("value"),
        })
    return {"status": status, "page": pagination["current"], "page_size": pagination["pageSize"],
            "total": pagination["total"], "items": rows}


def read_items(client, args):
    _, api = COMMANDS["item-list"]
    scan = args.all_pages or args.item_id or args.title

    def fetch(page):
        payload = client.get("mtop", f"/{api}/1.0/", item_params(args.status, page))
        result = item_result(payload, args.status)
        if result["page"] != page:
            raise TbError(f"千牛请求第 {page} 页，却返回第 {result['page']} 页。", stage="数据检查")
        return result

    result = fetch(1 if scan else args.page)
    if not scan:
        return result
    size, total = result["page_size"], result["total"]
    if not isinstance(size, int) or size < 1 or not isinstance(total, int) or total < 0:
        raise TbError("千牛未返回正确的商品总数和分页大小。", stage="数据检查")
    pages = range(2, (total + size - 1) // size + 1)
    rows = {str(item["item_id"]): item for item in result["items"]}
    for page in pages:
        for item in fetch(page)["items"]:
            rows.setdefault(str(item["item_id"]), item)
    title = (args.title or "").strip().casefold()
    matched = [item for key, item in rows.items() if (not args.item_id or key == args.item_id)
               and title in (item["title"] or "").casefold()]
    return {"status": args.status, "total": total, "scanned": len(rows), "matched": len(matched), "items": matched}


def logistics(client, args):
    _, path = LOGISTICS[args.command]
    window = client.get("logistics", "/data/lg/rule/control/data/time")
    latest, earliest = window.get("bizDate"), window.get("startDate")
    if not latest:
        raise TbError("千牛未返回物流看板的可用日期。", stage="数据检查")
    day = args.date.strftime("%Y%m%d") if args.date else latest
    if day > latest or (earliest and day < earliest):
        raise TbError(f"物流看板可选日期为 {earliest} 至 {latest}。")
    data = client.get("logistics", path, {"bizDate": day, "timeDim": 30})
    if args.command == "logistics-exception-summary":
        if not isinstance(data, dict):
            raise TbError("千牛未返回物流异常指标。", stage="数据检查")
        data = {section: {"count": data.get(f"{section}StopCnt"), "rate": data.get(f"{section}StopRate")}
                for section in ("collection", "transfer", "sign")}
    return {"date": day, "days": 30, "data": data}


def overdue_shipments(client, page):
    result = client.get("shipments", "/user/queryOrderList",
                        {"pageSize": 20, "pageIndex": page, "listType": "overTimeUnConsign"}, raw=True)
    if not isinstance(result, dict) or not isinstance(result.get("data"), list):
        raise TbError("千牛未返回超时未发货订单列表。", stage="数据检查")
    orders = []
    for row in result["data"]:
        fields = {field["name"]: field.get("value") for field in row["baseInfo"]["fields"]}
        # 只输出识别订单和处理超时所需的字段。
        orders.append({"order_id": fields.get("orderId"), "trade_id": fields.get("tradeId"),
                       "items": [{"item_id": item.get("orderGoodsId"), "title": item.get("orderGoodsName")}
                                 for item in row.get("children", [])]})
    return {"page": result.get("pageIndex"), "page_size": result.get("pageSize"), "total": result.get("total"),
            "status": "overdue_unshipped", "orders": orders}


def build_parser():
    parser = argparse.ArgumentParser(prog="tb qianniu", description="千牛只读取数")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="检查浏览器登录和店铺接口")
    for name, (description, _) in COMMANDS.items():
        command = sub.add_parser(name, help=description)
        command.add_argument("--out", type=Path, help="保存为 JSON")
        if name == "refund-list":
            command.add_argument("--date", type=date.fromisoformat, help="申请起始日，默认近 7 天")
            command.add_argument("--end-date", type=date.fromisoformat, help="申请结束日，默认今天")
            command.add_argument("--page", type=int, default=1)
        if name == "item-list":
            command.add_argument("--status", choices=("on_sale", "in_stock"), default="on_sale",
                                 help="on_sale 出售中，in_stock 仓库中")
            command.add_argument("--page", type=int, default=1)
            command.add_argument("--all-pages", action="store_true", help="从第一页读取并合并全部商品")
            command.add_argument("--item-id", help="按商品 ID 筛选，自动查询全部页")
            command.add_argument("--title", help="按标题包含内容筛选，自动查询全部页")
    for name, (description, _) in LOGISTICS.items():
        command = sub.add_parser(name, help=description + "（近 30 天）")
        command.add_argument("--date", type=date.fromisoformat, help="截至日期，默认最新日期")
        command.add_argument("--out", type=Path, help="保存为 JSON")
    overdue = sub.add_parser("logistics-pay-consign-timeout", help="查询一页超时未发货订单")
    overdue.add_argument("--page", type=int, default=1)
    overdue.add_argument("--out", type=Path, help="保存为 JSON")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "logistics-pay-consign-timeout" and args.page < 1:
        parser.error("页码须至少为 1")
    if args.command == "item-list":
        if args.page < 1 or (args.page != 1 and (args.all_pages or args.item_id or args.title)):
            parser.error("页码须至少为 1，筛选和全量读取从第一页开始")
        if args.item_id is not None and not (args.item_id.isascii() and args.item_id.isdecimal()):
            parser.error("--item-id 必须是数字")
        if args.title is not None and not args.title.strip():
            parser.error("--title 不能为空")
    try:
        command = "shop-info" if args.command == "doctor" else args.command
        if command in LOGISTICS:
            payload = logistics(make_client(QIANNIU), args)
        elif command == "logistics-pay-consign-timeout":
            payload = overdue_shipments(make_client(QIANNIU), args.page)
        elif command == "item-list":
            payload = read_items(make_client(QIANNIU), args)
        else:
            params = {}
            if command == "refund-list":
                params = refund_params(args)
            _, api = COMMANDS[command]
            payload = make_client(QIANNIU).get("mtop", f"/{api}/1.0/", params)
            if isinstance(payload, dict) and any(payload.get(flag) is True for flag in ("bizCheckFail", "bizProcessFail", "systemError")):
                raise TbError("千牛返回业务失败，未读取到数据。", endpoint=api, stage="平台返回")
        if args.command == "doctor":
            if not payload:
                raise TbError("千牛店铺接口没有返回店铺信息。", stage="数据检查")
            print("千牛已连通，店铺信息查询通过。")
        else:
            output = json.dumps(payload, ensure_ascii=False, indent=2)
            if args.out:
                args.out.write_text(output + "\n", encoding="utf-8")
                print(f"已写入 {args.out}。")
            else:
                print(output)
    except (TbError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0
