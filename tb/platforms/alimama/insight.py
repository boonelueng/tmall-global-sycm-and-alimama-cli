"""读取万相台国际洞察页面已经核实的只读数据。"""
from datetime import date, timedelta

from ...core.errors import TbError


def read(client, path, params=None):
    payload = client.get("insight", path, params, raw=True)
    info = payload.get("info") if isinstance(payload, dict) else None
    if not isinstance(info, dict) or info.get("ok") is not True or payload.get("data") is None:
        raise TbError("万相台国际洞察未返回有效数据。", endpoint=path, stage="数据检查")
    return payload["data"]


def benchmark(client):
    data = read(client, "/api/shop/benchmark/list/dmp")
    rows = data.get("list") if isinstance(data, dict) else None
    default = next((r for r in rows or [] if isinstance(r, dict) and r.get("peerType") == 1
                    and r.get("benchmarkId")), None)
    if default is None:
        raise TbError("万相台国际未返回同行同层对标配置。", stage="数据检查")
    return default["benchmarkId"]


def latest_day(client, scene, path="/api/latestDay"):
    value = read(client, path, {"sceneCode": scene})
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise TbError("万相台国际洞察未返回最新可查日期。", stage="数据检查") from exc


def week(client, scene, end):
    latest = latest_day(client, scene)
    end = end or latest
    if end > latest:
        raise TbError(f"该洞察最新可查日期是 {latest}。")
    return {
        "beginDate": (end - timedelta(days=6)).isoformat(),
        "endDate": end.isoformat(),
        "peerBeginDate": (end - timedelta(days=13)).isoformat(),
        "peerEndDate": (end - timedelta(days=7)).isoformat(),
    }


def global_channels(client, end_date):
    period = week(client, "universalRoi", end_date)
    common = {"benchmarkId": benchmark(client), "attributionScale": 1, "attributionMode": 1}
    filters = dict(period, **common)
    channels = read(client, "/api/universal/roi/channel/list",
                    dict(filters, channelType=1, diffType=1, diffValue=""))
    if not isinstance(channels, dict) or not isinstance(channels.get("list"), list):
        raise TbError("万相台国际未返回全域渠道列表。", stage="数据检查")
    return {
        "period": period,
        "overview": read(client, "/api/universal/roi/dashboard", filters),
        "channels": channels["list"],
        "new_and_returning": read(client, "/api/universal/roi/crowd/dashboard",
                                  dict(common, datePeriod=7, endDate=period["endDate"])),
    }


def shop_goods(client, end_date, page, limit):
    period = week(client, "universalRoiGoods", end_date)
    common = dict(period, attributionScale=1, attributionMode=1)
    return {
        "period": period,
        "structure": read(client, "/api/goods/shop/gmv/structure", dict(common, benchmarkId=benchmark(client))),
        "categories": read(client, "/api/goods/cate/universal/roi/list",
                           dict(common, page=page, pageSize=limit, orderIndicator="alipayAmt", orderType="desc")),
    }


def saved_crowds(client, page, limit):
    data = read(client, "/api/dmp/crowd", {"currentPage": page, "pageSize": limit})
    if not isinstance(data, dict) or not isinstance(data.get("list"), list):
        raise TbError("万相台国际未返回人群列表。", stage="数据检查")
    fields = ("id", "crowdId", "crowdName", "groupId", "validDate", "coverage", "crowdSize",
              "highCoverage", "businessTypeName", "status", "isLookalike")
    return {"page": page, "pager": data.get("pager"),
            "crowds": [{k: row[k] for k in fields if k in row} for row in data["list"]]}


def crowd_power(client):
    day = latest_day(client, "onebpCrowdAssertDiagnoseLayer", "/api/assert/insight/latest/day")
    data = read(client, "/api/assert/insight/power")
    if not isinstance(data, dict):
        raise TbError("万相台国际未返回人群资产概览。", stage="数据检查")
    fields = ("shop", "peer", "diagnoseCrowdName", "dataUpdateTimeStamp", "mamaClubLevel")
    return {"date": day.isoformat(), "summary": {key: data[key] for key in fields if key in data},
            "levels": read(client, "/api/assert/insight/power/level", {"queryDate": day.isoformat()})}


def date_range(start, end, latest, default_days):
    end = end or latest
    start = start or end - timedelta(days=default_days - 1)
    if start > end or end > latest:
        raise TbError(f"起始日不能晚于结束日，结束日最晚为 {latest}。")
    return start.isoformat(), end.isoformat()


def scene_channels(client, start_date, end_date):
    latest = latest_day(client, "universalRoiGoods")
    start, end = date_range(start_date, end_date, latest, 29)
    rows = read(client, "/api/shop/mta/benchmark/list", {"sceneId": 1})
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict) or not rows[0].get("id"):
        raise TbError("万相台国际未返回场景对标配置。", stage="数据检查")
    filters = {"sceneLevel": 1, "startDate": start, "endDate": end}
    return {"date": start, "end_date": end,
            "structure": read(client, "/api/shop/mta/analysis/structure", dict(filters, benchmarkId=rows[0]["id"])),
            "channels": read(client, "/api/shop/mta/channel/list", filters)}


def grass_effect(client, start_date, end_date):
    # 页面使用 30 天累计归因，最近 30 天尚未结算。
    latest = latest_day(client, "mtaEffectAnaly") - timedelta(days=30)
    start, end = date_range(start_date, end_date, latest, 30)
    filters = {"effDays": 30, "beginDate": start, "endDate": end}
    return {"date": start, "end_date": end, "attribution_days": 30,
            "by_date": read(client, "/api/mta/period", dict(filters, showType=1)),
            "by_scene": read(client, "/api/mta/scene",
                             dict(filters, showType=2, sceneType=1, sceneCode="mta_scene_switch_on"))}


def item_channels(client, item_id, page, limit):
    if not item_id.isascii() or not item_id.isdecimal():
        raise TbError("--item-id 必须是数字。")
    item = {"itemId": item_id}
    data = read(client, "/api/goods/benchmark/list", item)
    rows = data.get("list") if isinstance(data, dict) else None
    selected = next((row for row in rows or [] if isinstance(row, dict) and row.get("type") == 1
                     and row.get("benchmarkId")), None)
    if selected is None:
        raise TbError("指定商品没有返回同行对标配置，请核对商品 ID。", stage="数据检查")
    peer = dict(item, benchmarkId=selected["benchmarkId"])
    return {
        "item_id": item_id, "traffic_days": 30,
        "traffic": read(client, "/api/goods/analysis/flow/performance", dict(peer, period=30)),
        "diagnosis": read(client, "/api/goods/analysis/grow/diagnose", peer),
        "campaign_overview": read(client, "/api/goods/analysis/campaign/overview", item),
        "keyword_campaigns": read(client, "/api/goods/analysis/campaign/list",
                                  dict(item, type=0, marketScene="onebpSearch", orderIndicator="", orderType="",
                                       page=page, pageSize=limit)),
    }


def keyword_traffic(client, keyword, limit):
    word = keyword.strip()
    if not word or len(word) > 100:
        raise TbError("关键词须包含 1 至 100 个字符。")
    path = "/bidword/suggest/kr/list.json"
    body = {"bizCode": "onebpSearch", "type": "kr_lljxSearch", "adgroupId": "", "campaignId": "", "word": word}
    data = client.post("main", path, body, params={"bizCode": "onebpSearch"})
    if not isinstance(data, dict) or not isinstance(data.get("list"), list):
        raise TbError("万相台国际未返回关键词流量解析列表。", endpoint=path, stage="数据检查")
    fields = ("word", "searchIndex", "competitionIndex", "trendIndex", "trendIndexRange", "impression",
              "marketAverageBid", "marketClickRate", "marketClickConversionRate", "predictClick",
              "mtaRoi", "reasonTagList", "relevanceType")
    return {"keyword": word, "total": data.get("count"),
            "keywords": [{k: row[k] for k in fields if k in row} for row in data["list"][:limit]]}


def read_component(client, module, code, params, name):
    path = "/cube/triggerDynamicModule.json"
    body = {"moduleId": module, "bizCode": code, "params": params}
    response = client.post("main", path, body, params={"bizCode": code})
    layout = response.get("data") if isinstance(response, dict) else None
    components = layout.get("compList", {}) if isinstance(layout, dict) else {}
    for component in components.values() if isinstance(components, dict) else ():
        if not isinstance(component, dict):
            continue
        ext = component.get("compExt")
        if component.get("cname") == name and isinstance(ext, dict):
            return ext
    raise TbError(f"万相台国际未返回「{name}」数据。", endpoint=path, stage="数据检查")


def keyword_trends(client, limit):
    code = "onebpSearch"
    component = read_component(client, 6687, code, {"bizCode": code, "tab": "member_item_search"}, "可切换趋势列表")
    rows = component.get("list")
    if not isinstance(rows, list):
        raise TbError("万相台国际未返回趋势话题列表。", stage="数据检查")
    fields = ("topicId", "topicName", "topicCate", "topicDs", "topicSource", "brandSource",
              "topicType", "capacity", "weekCapacityChangeRatioPer", "relationScore")
    return {"total": len(rows), "topics": [{k: row[k] for k in fields if k in row} for row in rows[:limit]]}


def industry_events(client):
    rows = read_component(client, 1733, "universalBP", {}, "未来30天重要节点活动").get("list")
    if not isinstance(rows, list):
        raise TbError("万相台国际未返回行业活动列表。", stage="数据检查")
    fields = ("name", "description", "startTime", "endTime", "nodeType", "vsStartTime", "vsEndTime")
    return {"days": 30, "events": [{k: row[k] for k in fields if k in row} for row in rows]}


def keyword_competition(client, cate_id, end_date):
    if not 0 < cate_id < 2**53:
        raise TbError("--cate-id 必须是有效的二级类目 ID。")
    period = week(client, "universalRoiGoods", end_date)
    params = {"catelv2Id": cate_id, "wordType": "E", "dataType": 1,
              "startTime": period["beginDate"], "endTime": period["endDate"]}
    chart = read_component(client, 5686, "universalBP", params, "带筛选的图表")
    groups = chart.get("chartGroup", [])
    data = groups[0].get("data") if isinstance(groups, list) and groups and isinstance(groups[0], dict) else None
    if not isinstance(data, list):
        raise TbError("万相台国际未返回市场渗透率数据。", stage="数据检查")
    fields = ("displayWord", "wordType", "sePvCnt", "marketShare", "targetMarketShare",
              "marketShareGrade", "targetMarketShareGrade", "compareTarget", "adgroupCnt")
    return {"category_id": cate_id, "date": period["beginDate"], "end_date": period["endDate"],
            "keywords": [{k: row[k] for k in fields if k in row} for row in data]}
