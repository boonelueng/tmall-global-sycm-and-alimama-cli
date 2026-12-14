"""达摩盘自选参考成功品，按成长阶段比较推广结构。"""
from datetime import date, datetime, timedelta, timezone
from math import isfinite

from ...core.errors import TbError


def daily(row):
    # 页面返回的是权重，不能当作竞品预算或成交金额。
    weights = {k: v for k, v in row.items() if k.endswith("消耗占比")}
    complete = weights and all(type(v) in (int, float) and isfinite(v) and v >= 0 for v in weights.values())
    total = sum(weights.values()) if complete else None
    return {"date": row.get("date"), "gmv_trend": row.get("gmv"),
            "shares": {k: v / total if total else None for k, v in weights.items()}}


def growth(client, args):
    if not 0 < args.item_id < 2**53:
        raise TbError("请输入本店商品编号。")
    today = datetime.now(timezone(timedelta(hours=8))).date()
    end = args.end_date or today - timedelta(days=1)
    if end >= today:
        raise TbError("请选择已结束的日期。")
    start = end - timedelta(days=30)

    def read(path, **filters):
        return client.get("competition", "/api/goods/grow/" + path,
                          dict(bizCode="dmp", itemId=args.item_id, **filters))

    data = read("define/success/load")
    if not isinstance(data, dict) or not isinstance(data.get("list"), list):
        raise TbError("达摩盘未返回参考商品列表。")
    references = [{k: r.get(k) for k in ("itemId", "itemTitle", "itemPictUrl", "desc")} for r in data["list"]]
    result = dict(item_id=args.item_id, references=references, stages=[], daily=[])
    if not references and args.reference_id is None:
        return result
    ref = args.reference_id if args.reference_id is not None else references[0]["itemId"]
    if not str(ref).isdecimal() or not any(str(ref) == str(r["itemId"]) for r in references):
        raise TbError("参考商品不在当前列表中，请先省略 --reference-id 查看可用商品。")
    path = read("define/line/data", successItemId=ref, startDate=str(start), endDate=str(end))
    if not isinstance(path, dict) or not all(isinstance(path.get(k), list) for k in ("lineInfo", "stages")):
        raise TbError("达摩盘未返回成长路径。")
    stages = [{k: r.get(k) for k in ("stage", "title", "rangeTime", "metricText")} for r in path["stages"]]
    result.update(reference_id=ref, date=str(start), end_date=str(end), stages=stages,
                  daily=[daily(r) for r in path["lineInfo"]],
                  note="每日成交趋势和按渠道权重计算的占比仅供对比。成功品数据经平台模糊处理，不能还原精确金额。")
    if not stages and args.stage is None:
        return result
    stage = next((r for r in stages if args.stage is None or str(r["stage"]) == str(args.stage)), None)
    if not stage:
        raise TbError("所选成长阶段不存在，请先省略 --stage 查看阶段列表。")
    try:
        first, last = [datetime.strptime(s, "%Y%m%d").date() for s in (stage["rangeTime"] or "").split("~")]
    except ValueError as exc:
        raise TbError("平台返回的成长阶段日期格式不正确。") from exc
    if not start <= first <= last <= end:
        raise TbError("成长阶段日期不在选定区间内。")
    params = dict(succItemIds=ref, startDate=str(first), endDate=str(last))
    scenes = read("comparison/scene", **params)
    keywords = read("comparison/scene/keyword", **params)
    if not isinstance(scenes, list) or not isinstance(keywords, dict):
        raise TbError("推广场景或关键词数据格式异常。")
    result.update(selected_stage=stage, scenes=scenes, keywords=keywords, strategies={})
    for scene in scenes:
        key = str(scene.get("sceneId"))
        if key.isdecimal() and key not in result["strategies"]:
            rows = read("comparison/scene", sceneLevel1Id=key, **params)
            if not isinstance(rows, list):
                raise TbError("未返回推广策略列表。")
            result["strategies"][key] = rows
    return result
