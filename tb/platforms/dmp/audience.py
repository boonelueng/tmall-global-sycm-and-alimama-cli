"""读取当前店铺的人群资产、覆盖和画像标签。"""
import os
from datetime import date, timedelta
from math import isfinite

from ...core.errors import TbError

HOST = "audience"
GROUPS = {"user": 3084, "category": 3090, "channel": 3091, "private": 3092}
DEFAULT_TAGS = {"category": (151343,), "channel": (150471, 150465, 150492), "private": (150561,)}
CROWDS = {"old": ("3", "老客", "4,5"), "new": ("2", "新客", "2,3"), "potential": ("1", "潜客", "1")}


def shop_context(client):
    query = {"bizCode": "dmp", "_tb_token_": client.cookie("_tb_token_") or ""}
    login = client.get(HOST, "/api_2/login/loginuserinfo", query)
    user = login.get("loginUser") or {}
    shop_id, csrf = user.get("shopId"), login.get("csrfId")
    if not shop_id or not csrf:
        raise TbError("达摩盘未返回店铺和会话信息。", stage="登录检查", hint=client.login_hint)
    expected = os.environ.get("TB_SHOP")
    if expected and str(shop_id) != expected:
        raise TbError("达摩盘当前店铺与指定店铺不一致。", stage="店铺检查")
    return {"shop_id": str(shop_id), "shop_name": user.get("nickname")}, dict(query, _csrf=csrf, csrfId=csrf)


def asset_context(client, args, part):
    shop, query = shop_context(client)
    ranges = client.get(HOST, "/api_2/asset/dateRange", query)
    overview = next((row for row in ranges if row.get("partName") == part), None)
    if not overview:
        raise TbError("达摩盘未返回资产数据的可选日期。", stage="数据检查")
    first, latest = date.fromisoformat(overview["minDate"]), date.fromisoformat(overview["maxDate"])
    end = args.end_date or latest
    if not first <= end <= latest:
        raise TbError(f"资产分析支持 {first} 至 {latest}，请检查日期。")
    benchmarks = client.get(HOST, "/api_2/shop/benchmark/list", query).get("list") or []
    benchmark = next((row for row in benchmarks if row.get("peerType") == 1), None)
    if not benchmark:
        raise TbError("达摩盘没有为当前店铺返回同行对标配置。", stage="数据检查")
    return shop, first, end, dict(query, endDate=end.isoformat(), benchmarkId=benchmark["benchmarkId"])


def assets(client, args):
    shop, first, end, query = asset_context(client, args, "overview")
    start = args.date or max(first, end - timedelta(days=6))
    if not first <= start <= end:
        raise TbError(f"资产分析起始日期须在 {first} 至 {end}。")
    filters = dict(query, peerType=1)
    period = dict(filters, startDate=start.isoformat())
    return {"shop": shop, "date": start.isoformat(), "end_date": end.isoformat(),
            "overview": client.get(HOST, "/api_2/asset/overview", period),
            "trend": client.get(HOST, "/api_2/asset/shopAssetTrend", period),
            "transfer": client.get(HOST, "/api_2/asset/transfer/overview", filters),
            "channel_increase": client.get(HOST, "/api_2/asset/channelIncrease", filters)}


def transfer(client, args):
    shop, _, end, query = asset_context(client, args, "transfer")
    sources = ("新增", "潜客", "访问", "兴趣", "首购", "复购")
    result = {"shop": shop, "date": (end - timedelta(days=29)).isoformat(), "end_date": end.isoformat(),
              "transfers": [], "deepen_rates": []}
    for level, source in enumerate(sources):
        data = client.get(HOST, "/api_2/asset/transfer", dict(query, peerType=1, flowType=1, levelId=level))
        records = data.get("transerList") if isinstance(data, dict) else None
        if not isinstance(records, list):
            raise TbError("达摩盘未返回人群流转明细。", stage="数据检查")
        result["deepen_rates"].append({"source": source, "shop": data.get("deepenRate"),
                                      "peer": data.get("deepenRatePeer")})
        for row in records:
            fields = ("initState", "finalState", "levelId", "levelName", "uv", "uvPeer", "uvRate", "uvRatePeer")
            result["transfers"].append(dict(source=source, **{k: row[k] for k in fields if k in row}))
    return result


def peer_exchange(client, args):
    shop, _, end, query = asset_context(client, args, "flow")
    result = {"shop": shop, "date": (end - timedelta(days=29)).isoformat(), "end_date": end.isoformat()}
    for flow, field in ((1, "inflow"), (2, "outflow")):
        data = client.get(HOST, "/api_2/asset/peer/exchange", dict(query, flowType=flow, periodType=1))
        if not isinstance(data, list):
            raise TbError("达摩盘未返回竞店流入流出榜。", stage="数据检查")
        result[field] = [{k: row[k] for k in ("memberName", "assetValue", "flowRank") if k in row} for row in data]
    return result


def select_people(options, crowd_info=None):
    criteria = {"selects": options}
    selected = {"operator": 1, "selects": [], "selectTagOptionSet": [criteria]}
    included = {"operator": 1, "selects": [], "selectTagOptionSet": [selected]}
    crowd = {"operator": 4, "selects": [], **(crowd_info or {}),
             "selectTagOptionSet": [included, {"operator": 2, "selects": [], "selectTagOptionSet": []}]}
    return {"operator": 1, "selects": [], "selectTagOptionSet": [crowd, {"operator": 1, "selectTagOptionSet": []}]}


def compare_distribution(crowd, baseline):
    def key(row):
        return row.get("tagOptionGroupId"), row.get("optionValue")

    network = {key(row): row for row in baseline.get("chartDataFull", [])}
    rows = []
    for row in crowd.get("chartDataFull", []):
        match = network.get(key(row))
        if match is None:
            continue
        try:
            rate, network_rate = float(row["rate"]), float(match["rate"])
        except (KeyError, ValueError, TypeError):
            continue
        tgi = round(rate / network_rate * 100, 2) if network_rate > 0 else None
        if isfinite(rate) and isfinite(network_rate) and (tgi is None or isfinite(tgi)):
            rows.append({"option": row.get("optionName"), "rate": rate, "all_network_rate": network_rate,
                         "tgi": tgi})
    return rows


def portrait(client, args):
    shop, query = shop_context(client)
    crowd_id, crowd_name, segment = CROWDS[args.crowd]
    tags = client.post(HOST, "/api_2/analysis/insight/tag/list",
                       {"tagGroupIds": [GROUPS[args.group]], "crowdId": crowd_id}, params=query)
    catalog = {row["id"]: row.get("tagName") for row in tags if isinstance(row, dict) and isinstance(row.get("id"), int)}
    defaults = DEFAULT_TAGS.get(args.group, tuple(catalog)[:4])
    selected = list(dict.fromkeys(args.tag_id or [tag for tag in defaults if tag in catalog]))
    if not selected or any(tag not in catalog for tag in selected):
        raise TbError("指定标签不属于该画像分组，或该分组没有可用标签。")
    tag_name = "潜在人群抽样虚拟标签" if args.crowd == "old" else "人群抽样虚拟标签"
    choices = [{"optionGroupId": 130239, "tagId": 213740, "tagName": tag_name, "values": shop["shop_id"], "names": "店铺"},
               {"optionGroupId": 130240, "tagId": 213740, "tagName": tag_name, "values": segment, "names": crowd_name}]
    if args.crowd == "old":
        choices.reverse()
    crowd_flag = "__isSuper" if args.crowd == "old" else "__isPotential"
    criteria = {"selectTagOptionSet": select_people(choices, {"name": crowd_name, "id": crowd_id, crowd_flag: True}),
                "crowdId": crowd_id}
    coverage = client.post(HOST, "/api_2/analysis/insight/coverage", criteria, params=query)
    category = client.get(HOST, "/api_2/shop/main/cate", query)
    body = dict(criteria, version="2.0", needUnknown=False, ext={},
                effectQuery={"indexTypes": ["ctr", "ppc"], "cateId": str(category), "deliverType": 4})
    distributions = {str(tag): client.post(HOST, f"/api_2/analysis/tag/{tag}", body, params=query)
                     for tag in selected}
    result = {"shop": shop, "crowd": crowd_name, "group": args.group, "coverage": coverage,
              "tags": catalog, "distributions": distributions}
    if args.compare_all:
        baseline = select_people([{"tagId": 114554, "optionGroupId": 12685, "values": "0,1"}])
        compare = {key: val for key, val in body.items() if key != "crowdId"}
        compare["selectTagOptionSet"] = baseline
        distributions_all = {
            str(tag): client.post(HOST, f"/api_2/analysis/tag/{tag}", compare, params=query)
            for tag in selected
        }
        result["comparison"] = {"name": "全网", "distributions": distributions_all,
                                "tgi": {tag: compare_distribution(distributions[tag], baseline)
                                        for tag, baseline in distributions_all.items()}}
    return result
