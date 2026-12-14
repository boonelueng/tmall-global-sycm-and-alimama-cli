"""生意参谋分模块只读分析。"""
import json
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from ...core.errors import TbError

COMMANDS = {
    "market-rank": "按类目读取交易总量榜、交易增速榜、新品流量榜和商品关键词",
    "rival-items": "已监控竞品的交易、访客及增速",
    "rival-shops": "已监控竞店的交易、访客及增速",
    "search-conversion": "无线端本店引流词，按支付买家数排序",
    "traffic-loss": "单品渠道访客与上周同日对比、潜在流失去向",
    "customer-repeat": "已购客户回访、复购和同行对比",
    "repeat-products": "全店1、3、6个月复购率和复购商品前三名",
    "tmall-global": "天猫国际能力概览和能力明细",
    "service-overview": "客服团队核心指标概览",
    "item-experience": "商品详情跳失楼层、服务对标和近30天内容成交",
}


def fetch(args, get):
    name = args.command_name
    today = datetime.now(timezone(timedelta(hours=8))).date()
    end = args.date or today - timedelta(days=1)
    days = args.days
    if end >= today:
        raise TbError("请选择已结束的日期。")
    start = end - timedelta(days=days - 1)
    period = dict(dateRange=f"{start}|{end}", dateType="day" if days == 1 else f"recent{days}")
    page = dict(page=getattr(args, "page", 1), pageSize=10)
    if page["page"] < 1:
        raise TbError("页码至少为 1。")
    result = dict(date=str(start), end_date=str(end))
    if name == "market-rank":
        if args.cate_id <= 0:
            raise TbError("请填写叶子类目 ID。")
        params = dict(period, **page, cateId=args.cate_id, rankType=args.rank, minPrice="", maxPrice="",
                      priceSeg="", sellerType="-1", keyWord=args.keyword, cateFlag="0",
                      indexCode="uv,payByrCnt,cartByrCnt" if args.rank == "newitm_ipv" else "payByrCnt,uv", marketVersion="free")
        result["data"] = get("/mc/mq/mkt/item/offline/rank.json", params, "/mc/free/market_rank")
    elif name in ("rival-items", "rival-shops"):
        path = "item/monitor/list" if name == "rival-items" else "v2/shop/monitor/listShop"
        params = dict(period, **page, order="desc", orderBy="payByrCntIndexFree", sellerType="-1",
                      indexCode="payByrCntIndexFree,payByrCntCycleCrc,uvIndexFree,uvCycleCrc", marketVersion="free")
        result["data"] = get("/mc/ci/free/" + path + "/page.json", params, "/mc/free/ci_monitor")
    elif name == "search-conversion":
        params = dict(period, **page, order="desc", orderBy=args.sort, device="2", kwType="se_keyword",
                      indexCode="uv,goodsCartByrCnt,goodsCltByrCnt,payOrderUserCnt,payConvertRate")
        result["data"] = get("/flow/v4/shop/wordAide/drainageSearch.json", params, "/flow/monitor/keyword_assistant")
        records = result["data"].get("data") if isinstance(result["data"], dict) else None
        if not isinstance(records, list):
            raise TbError("生意参谋未返回搜索词列表。")
        result["paid_terms_on_page"] = [r.get("seKeyword") for r in records
                                        if (number(r.get("payOrderUserCnt")) or 0) > 0]
    elif name == "customer-repeat":
        ext = dict(needCycleCrc=True, sceneCode="hasPurchased", needYearSyncCrc=True, pluginFlag="customerOverview")
        fields = ("repeatByrRate6m,hasPurchaseCnt,hasPurchasePayRate,hasPurchaseReCall,hasPurchaseUbyCnt,"
                  "hasPurchaseUbyCntRate,rePurchasedPayAmount,hasPurchasePayAmtRatio,hasPurchasePct,"
                  "hasPurchasedSubOrdCnt,hasPurchasedSubOrdRatio")
        params = dict(period, domainCode="tao.shop.customer.overview", device="0", bizCode="sycm_pc",
                      pluginFlag="customerOverview", showType="overview", needPeriodsCrc="true",
                      extMap=json.dumps(ext, separators=(",", ":")),
                      indexCodes="statDate," + fields + "," + ",".join(k+"AvgGood" for k in fields.split(",")))
        result["data"] = get("/domain/oneQuery.json", params, "/cc/customer/regular")
    elif name == "repeat-products":
        params = dict(period, needCycleCrc="true", domainCode="tao.shop.customer.overview",
                      showType="overview", device="0",
                      indexCodes="statDate,repurchaseTop1ItemId,repurchaseTop2ItemId,repurchaseTop3ItemId,"
                                 "repurchaseTop1CustomerCnt,repurchaseTop2CustomerCnt,repurchaseTop3CustomerCnt,"
                                 "repeatByrRate1m,repeatByrRate3m,repeatByrRate6m,repurchaseTopItem")
        result["data"] = get("/domain/oneQuery.json", params, "/cc/customer/regular")
    elif name == "tmall-global":
        for key in ("overview", "detail"):
            result[key] = get(f"/xsite/tmallOverseas/ability/{key}.json", period, "/xsite/tmall-global/index.htm")
        result["has_data"] = bool(result["overview"] or result["detail"])
    elif name == "service-overview":
        day = end.strftime("%Y%m%d")
        params = dict(dateRange="1d", dateType="day", startDate=day, endDate=day, excludeDates="")
        result["data"] = get("/csp/api/core/monitor/overview/list", params, "/qos/service/core_monitor/new")
    return result


def number(cell):
    value = cell.get("value") if isinstance(cell, dict) else cell
    return value if type(value) in (int, float) else None


def diagnose(name, item_id, day, cookies):
    from . import item
    if not item_id.isascii() or not item_id.isdecimal() or int(item_id) <= 0:
        raise TbError("商品 ID 须为正整数。")
    common = dict(item_id=item_id, start_date=str(day), end_date=str(day), cookies=cookies)
    result = dict(item_id=item_id, date=str(day))
    if name == "traffic-loss":
        def sources(when):
            query = dict(common, start_date=str(when), end_date=str(when))
            data = item.fetch_item_preset("item-flow-source", page_no=1, page_size=20, **query)
            return item.flatten_source_tree(data.get("data") or [])

        previous = day - timedelta(days=7)
        current = sources(day)
        baseline = {r["_path"]: number(r.get("uv")) for r in sources(previous)}
        changes = []
        for r in current:
            uv, prior = number(r.get("uv")), baseline.get(r["_path"])
            change = uv-prior if uv is not None and prior is not None else None
            changes.append(dict(channel=r["_path"], visitors=uv, prior_visitors=prior, change=change,
                                buyers=number(r.get("payByrCnt")), revenue=number(r.get("payAmt"))))
        current_paths = {r["_path"] for r in current}
        changes.extend(dict(channel=path, visitors=None, prior_visitors=uv, change=None, buyers=None, revenue=None)
                       for path, uv in baseline.items() if path not in current_paths)
        result.update(compare_date=str(previous), channels=sorted(changes, key=lambda r: (r["change"] is None, r["change"])),
                      potential_loss=item.fetch_item_loss_risk(crowd_type="ptl-loss", **common),
                      note="按同名渠道对比上周同日。只在一期出现的渠道不计算变化。父子渠道不可相加。潜在流失商品为预测，不能推断实际去向。")
    else:
        detail = item.fetch_item_detail(**common)
        floors = item.flatten_detail_floors(detail["floors"])
        ranked = [r for r in floors if number(r.get("itemLossRate")) is not None
                  and (number(r.get("itemExposeUv")) or 0) > 0]
        ranked.sort(key=lambda r: number(r["itemLossRate"]), reverse=True)
        service = item.fetch_item_service(**common)
        since = str(day - timedelta(days=29))
        content = item.fetch_item_content(**dict(common, start_date=since))
        result.update(detail=detail["overview"], floors=floors, high_loss_floors=ranked[:3],
                      service=service, content_start=since, content=content)
    return result


def run(args):
    from .cli import _api_get, load_taobao_cookies
    cookies = load_taobao_cookies()

    def get(path, params, page):
        query = dict(params, token=cookies.get("_tb_token_", ""), _=int(time.time()*1000))
        payload = _api_get(path, query, cookies, referer="https://sycm.taobao.com"+page)
        if path.startswith("/xsite/tmallOverseas/"):
            content = payload.get("content") or {}
            if payload.get("hasError") or content.get("code") not in (0, "0", 200, "200"):
                raise TbError(f"天猫国际返回 {content.get('code')}：{content.get('message') or '暂无数据'}", endpoint=path)
            payload = content
        if not isinstance(payload.get("data"), (list, dict)):
            raise TbError("平台未返回有效数据。", endpoint=path)
        return payload["data"]

    if args.command_name in ("traffic-loss", "item-experience"):
        today = datetime.now(timezone(timedelta(hours=8))).date()
        day = args.date or today - timedelta(days=1)
        if day >= today:
            raise TbError("请选择已结束的日期。")
        data = diagnose(args.command_name, args.item_id, day, cookies)
    else:
        data = fetch(args, get)
    output = json.dumps(data, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(output+"\n", encoding="utf8")
    else:
        print(output)


def register(sp):
    for name, desc in COMMANDS.items():
        sub = sp.add_parser(name, help=desc)
        sub.set_defaults(func=run, command_name=name, days=1)
        sub.add_argument("--date", type=date.fromisoformat, help="结束日，默认昨天")
        sub.add_argument("--out", type=Path, help="保存 JSON")
        if name in ("market-rank", "rival-items", "rival-shops", "search-conversion"):
            sub.add_argument("--page", type=int, default=1)
        if name in ("traffic-loss", "item-experience"):
            sub.add_argument("--item-id", required=True)
        elif name not in ("tmall-global", "service-overview", "repeat-products"):
            sub.add_argument("--days", type=int, choices=[1, 7] if name == "search-conversion" else [1, 7, 30],
                             default=7 if name == "market-rank" else 1)
        if name == "market-rank":
            sub.add_argument("--rank", choices=["gmv", "growth", "newitm_ipv"], default="gmv",
                             help="交易总量、交易增速、新品流量")
            sub.add_argument("--cate-id", type=int, required=True, help="市场排行叶子类目 ID")
            sub.add_argument("--keyword", default="", help="筛选商品关键词")
        if name == "search-conversion":
            sub.add_argument("--sort", choices=["payOrderUserCnt", "uv"], default="payOrderUserCnt")
