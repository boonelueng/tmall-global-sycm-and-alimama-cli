"""万相台国际的市场、竞品与全域渠道只读查询。"""
from datetime import datetime, timedelta, timezone

from ...core.errors import TbError
from . import insight


def today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def identifier(value):
    if type(value) is not int or not 0 < value < 2**53:
        raise TbError("类目或商品编号必须是有效正整数。")
    return value


def rows(value, label):
    if not isinstance(value, list) or not all(isinstance(r, dict) for r in value):
        raise TbError(f"万相台国际未返回{label}列表。", stage="数据检查")
    return value


def select(records, fields):
    return [{k: r[k] for k in fields.split() if k in r} for r in records]


def component(client, module, params, name="绑定数据流专用"):
    return insight.read_component(client, module, "universalBP", params, name)


def chart(client, module, params, name="带筛选的图表"):
    groups = rows(component(client, module, params, name).get("chartGroup"), name)
    if not groups:
        raise TbError(f"万相台国际未返回「{name}」图表。")
    return rows(groups[0].get("data"), name)


def previous_year(day):
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return day.replace(year=day.year - 1, day=28)


def forecast(client, category):
    choices = insight.read_component(client, 1638, "onebpSearch", {}, "下拉框单选")
    categories = select(rows(choices.get("list"), "一级类目"), "cateLevel1Id cateLevel1Name")
    if not categories:
        raise TbError("没有可查询的行业类目。")
    category = identifier(category if category is not None else categories[0].get("cateLevel1Id"))
    day = today()
    start, end = day - timedelta(days=7), day + timedelta(days=5)
    hourly = dict(startTime=day.isoformat(), endTime=None, vsStartTime=(day - timedelta(days=1)).isoformat(),
                  vsEndTime=None, cateLevel1Id=category)
    daily = dict(startTime=start.isoformat(), endTime=end.isoformat(), vsStartTime=previous_year(start).isoformat(),
                 vsEndTime=previous_year(end).isoformat(), cateLevel1Id=category)
    fields = "time pv pvText ppd ppdText ppc ppcText"
    return {"category_id": category, "categories": categories, "date": day.isoformat(),
            "metric": "行业付费展现指数。pv 为当期，ppd 为对比期，ppc 为预测，空值表示未提供。",
            "hourly": select(chart(client, 1781, hourly), fields),
            "daily": select(chart(client, 1782, daily), fields)}


def keyword_history(client, keyword, category, end_date):
    word = keyword.strip()
    if not 1 <= len(word) <= 50:
        raise TbError("关键词须包含 1 至 50 个字符。")
    gray = dict(needGray=True, sortGray=True)
    start, end = insight.date_range(None, end_date, today() - timedelta(days=1), 30)
    params = dict(bizCode="onebpSearch", originalWordList=[word], adgroupIds="", **gray)
    options = rows(component(client, 1571, params, "类目列表").get("list"), "关键词类目")
    categories = select(rows(options[0].get("cateList") if options else [], "词类目"), "cateId cateName")
    if category is None and not categories:
        raise TbError("未找到匹配类目，请换词或指定 --category。")
    category = identifier(category if category is not None else categories[0].get("cateId"))
    params = dict(wordCategoryList=[dict(word=word, cateId=category)], startTime=start, endTime=end,
                  isShowWordVs=1, isShowAdgroupVs=0, isShowShopVs=0, wordList=word,
                  strategyBidwordNameEqual=word, vsName="", campaignAdgroupText="&nbsp;", **gray)
    data = chart(client, 1541, params, "词对比")
    fields = ("avgPrice", "impressionIndex", "clickIndex", "competitionIndex", "ctr", "cvr")
    trend = [dict(date=r.get("theDate"), **{k: r.get(word + k) for k in fields}) for r in data]
    latest = insight.latest_day(client, "universalRoiGoods")
    since, until = insight.date_range(None, min(end_date or latest, latest), latest, 7)
    params = dict(startDate=since, endDate=until, originalWord=word, categoryId=category, dateType=7,
                  dateTypeText="过去7天（日均）", wordList=word, **gray)
    return {"keyword": word, "category_id": category, "categories": categories, "date": start, "end_date": end,
            "metric": "avgPrice 为市场均价，不能用于还原本店设置的出价。", "daily": trend,
            "interval_start": since, "interval_end": until,
            "price_intervals": select(chart(client, 1468, params), "priceInterval impressionIndex competition adgroupCntIndex")}


def competition_period(client, cate_id, end_date):
    category = identifier(cate_id)
    dates = insight.week(client, "universalRoiGoods", end_date)
    return dict(catelv2Id=category, startTime=dates["beginDate"], endTime=dates["endDate"])


def market_rank(client, cate_id, end_date):
    period = competition_period(client, cate_id, end_date)
    ranking = rows(component(client, 5760, period).get("resultList"), "类目排名")
    types = component(client, 5589, dict(period, wordType="E", dataType=1), "市场渗透率概况").get("resultList")
    if not isinstance(types, dict):
        raise TbError("万相台国际未返回分词类市场渗透率。")
    fields = "md_word_type marketShare marketShareGrade leadAdGmvRate"
    return {"period": period, "metric": "rank 为本店在类目中的排名比例，不代表某个关键词的广告位次。",
            "ranking": select(ranking, "rank marketShare marketShareGrade marketShareGradeAv"),
            "shop": select(rows(types.get("shop"), "本店"), fields),
            "compare": select(rows(types.get("compare"), "对标"), fields)}


def competitors(client, cate_id, end_date, item_id):
    period = competition_period(client, cate_id, end_date)
    items = rows(component(client, 5958, period).get("resultList"), "竞争商品")
    fields = ("itemIds itemName imgUrl charge impression alipayInshopNum competeFlowoutCnt competeFlowinCnt "
              "ctr cvr ecpc alipayInshopAmt precRankNum avgPvRank top1SlotImpressionRate top3SlotImpressionRate")
    result = {"period": period, "items": select(items, fields), "item_id": None, "inflow": [], "outflow": [],
              "metric": "关键词推广竞争商品榜，flowCnt 是流入或流出度。仅查询，不会发起跟投。"}
    if not items and item_id is None:
        return result
    if item_id is None:
        item_id = items[0].get("itemIds")
    if not any(str(item_id) == str(r.get("itemIds")) for r in items):
        raise TbError("所选商品未出现在该类目的竞争商品榜，请先省略 --item-id 查询。")
    params = dict(period, itemId=identifier(int(item_id) if str(item_id).isdecimal() else None))
    data = component(client, 5960, params).get("resultList")
    if not isinstance(data, dict):
        raise TbError("万相台国际未返回竞品流入流出明细。")
    result["item_id"] = params["itemId"]
    for key, name in (("cmpIn", "inflow"), ("cmpOut", "outflow")):
        result[name] = select(rows(data.get(key), "竞品"), "itemIds itemName imgUrl flowCnt")
    return result


def attribution(client, end_date):
    period = insight.week(client, "universalRoi", end_date)
    params = dict(period, benchmarkId=insight.benchmark(client), attributionScale=1,
                  channelType=1, diffType=1, diffValue="")
    result = {"period": period, "metric": "同一周期的渠道汇总，不能还原个人点击顺序。"}
    for mode, name in ((1, "last_click"), (2, "mta")):
        response = insight.read(client, "/api/universal/roi/channel/list", dict(params, attributionMode=mode))
        result[name] = rows(response.get("list") if isinstance(response, dict) else None, "渠道")
    return result
