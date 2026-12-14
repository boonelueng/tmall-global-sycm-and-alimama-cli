"""达摩盘市场机会洞察。"""
from datetime import date, timedelta

from ...core.errors import TbError

ROOT = "/api/subdivide/market/"


def opportunity(client, args):
    if not 0 < args.cate_id < 2**53:
        raise TbError("请提供有效的达摩盘分析类目 ID。")
    common = {"bizCode": "dmp"}
    latest = client.get("competition", "/api/latestDay", dict(common, sceneCode="subdivideMarketChance"))
    try:
        latest = date.fromisoformat(latest)
    except (TypeError, ValueError) as exc:
        raise TbError("市场机会未返回最新可查询日期。") from exc
    end = args.end_date or latest
    if end > latest:
        raise TbError(f"市场机会最新可查日为 {latest}。")
    base = dict(cateId=str(args.cate_id), periodType="1", date=end.isoformat())

    def post(path, **extra):
        data = client.post("competition", ROOT + path, dict(base, **extra), params=common)
        if not isinstance(data, dict):
            raise TbError("市场机会未返回有效数据。", endpoint=path)
        return data

    def records(data):
        if not isinstance(data, dict) or not isinstance(data.get("list"), list):
            raise TbError("达摩盘未返回市场机会列表。")
        return data["list"]

    options = records(client.get("competition", ROOT+"item/properties", dict(common, cateId=base["cateId"])))
    choices = [{"id": str(r["propertyId"]), "name": r.get("propertyName")} for r in options
               if isinstance(r, dict) and str(r.get("propertyId")).isdecimal() and 0 < int(r["propertyId"]) < 2**53]
    selected = next((r for r in choices if args.property_id is None or r["id"] == str(args.property_id)), None)
    if args.property_id is not None and not selected:
        raise TbError("该类目不支持指定属性，请省略 --property-id 查询可选属性。")
    overview = post("overview")
    growth = post("item/growth", propertyId=int(selected["id"])) if selected else None
    return {"date": str(end - timedelta(days=6)), "end_date": str(end), "cate_id": args.cate_id,
            "properties": choices, "selected_property": selected, "overview": overview, "growth": growth,
            "category_tracks": records(post("item/track/list", chanceCode="CATE")),
            "shop_tracks": records(post("item/track/list", chanceCode="SHOP"))}
