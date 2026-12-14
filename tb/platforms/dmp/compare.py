"""达摩盘打爆路径阶段对比。保留平台区间，不反推竞品金额。"""
from html import escape

from ...core.errors import TbError
from .audience import shop_context
from .growth import growth

KEYS = {"ipv": "商品浏览量", "marketingClick": "营销推广点击量", "naturalClick": "自然点击量",
        "alipayCnt": "成交笔数", "payConversionRate": "支付转化率", "averageOrderValue": "笔单价（元）",
        "cartRate": "加购率"}
RATES = {"payConversionRate", "cartRate", "chargeRatio", "ctr", "conversionRate"}


def report(client, args):
    data = growth(client, args)
    stage = data.get("selected_stage")
    if not stage:
        raise TbError("没有可对比的参考商品或成长阶段，请先用 growth-path 查看。")
    first, last = stage["rangeTime"].split("~")
    def iso(day):
        return f"{day[:4]}-{day[4:6]}-{day[6:]}"
    start, end = iso(first), iso(last)
    _, query = shop_context(client)
    body = dict(itemId=args.item_id, succItemIds=[str(data["reference_id"])],
                startDate=start, endDate=end, succStartDate=start, succEndDate=end)
    values = client.post("audience", "/api_2/goods/grow/comparison/key/indicators", body, params=query)
    if not isinstance(values, dict) or not any(isinstance(values.get(k), dict) for k in KEYS):
        raise TbError("达摩盘没有返回关键指标对比。")
    data["indicators"] = {k: {side: (values[k].get(side) if isinstance(values.get(k), dict) else None) for side in ("itemValue", "succItemValue")}
                          for k in KEYS}
    data["period"] = f"{start} 至 {end}"
    return data


def display(value, key=""):
    if value is None or value == "":
        return "—"
    if isinstance(value, (float, int)):
        if key in RATES:
            return f"{value:.2%}"
        return round(value, 4 if key == "gmv" else 2)
    return str(value)


def tables(d):
    ref = next(r for r in d["references"] if str(r["itemId"]) == str(d["reference_id"]))
    sides = [("itemValue", "本品"), ("succItemValue", "参考商品")]
    summary = [["本品编号", str(d["item_id"])], ["参考商品编号", str(d["reference_id"])],
               ["参考商品", ref["itemTitle"]], ["对比阶段", d["selected_stage"]["title"]],
               ["对比周期", d["period"]], ["路径周期", d["date"]+" 至 "+d["end_date"]]]
    if d.get("source_note"):
        summary.insert(0, ["数据来源", d["source_note"]])
    for side, name in sides:
        shares = [(s["chargeRatio"][side], s.get("sceneName")) for s in d["scenes"]
                  if isinstance((s.get("chargeRatio") or {}).get(side), (int, float))]
        if shares:
            share, scene = max(shares, key=lambda x: x[0])
            summary.append([name+"消耗占比最高的场景", f"{scene} · {share:.2%}"])
    own, rival = [d["keywords"].get(k) or [] for k in ("item", "succItem")]
    words = [{r["keywordName"] for r in rows if r.get("keywordName")} for rows in (own, rival)]
    summary.append(["双方列表共同关键词", len(words[0] & words[1])])
    summary.append(["读数说明", "— 表示未提供。区间为平台展示值。两件商品的适用场景可能不同，请先核对选品。"])
    summary.append(["趋势说明", d["note"]])
    yield "对比摘要", ["项目", "内容"], summary
    yield "关键指标", ["指标", "本品", "参考商品"], [
        [name]+[display(d["indicators"][key][side], key) for side, _ in sides] for key, name in KEYS.items()]
    yield "成长阶段", ["编号", "阶段", "日期", "平台描述"], [
        [s["stage"], s["title"], s["rangeTime"], s["metricText"]] for s in d["stages"]]
    fields = ["chargeRatio", "charge", "impression", "click", "ctr", "cpc", "directDealAmount", "directRoi"]
    for title, rows in (("推广场景", d["scenes"]), ("策略明细", [s for group in d["strategies"].values() for s in group])):
        yield title, ["名称", "对象", "消耗占比", "消耗", "展现", "点击", "点击率", "点击成本", "直接成交额", "直接ROI"], [
            [r.get("sceneName"), label]+[display((r.get(k) or {}).get(side), k) for k in fields]
            for r in rows for side, label in sides]
    for name, rows in (("本品关键词", own), ("参考商品关键词", rival)):
        yield name, ["关键词", "词类", "两边均出现", "展现", "点击", "点击率", "转化率"], [
            [r.get("keywordName"), r.get("keywordType"), "是" if r.get("keywordName") in words[0] & words[1] else "否"]
            + [display((r.get(k) or {}).get("indicatorValue"), k) for k in ("impression", "click", "ctr", "conversionRate")]
            for r in rows]
    channels = list(dict.fromkeys(k for day in d["daily"] for k in day["shares"]))
    yield "每日趋势", ["日期", "成交趋势值"]+channels, [
        [r["date"], display(r["gmv_trend"], "gmv")]+[display(r["shares"].get(k), "chargeRatio") for k in channels]
        for r in d["daily"]]


def export(data, path):
    sections = list(tables(data))
    if path.suffix.lower() == ".xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
        book = Workbook()
        book.remove(book.active)
        for name, headers, rows in sections:
            ws = book.create_sheet(name)
            ws.freeze_panes = "B2"
            for i, row in enumerate([headers]+rows, 1):
                for j, v in enumerate(row, 1):
                    cell = ws.cell(i, j, display(v))
                    if isinstance(cell.value, str):
                        cell.data_type = "s"
                    cell.font = Font(name="微软雅黑", size=10, bold=i == 1, color="FFFFFF" if i == 1 else "19354B")
                    cell.fill = PatternFill("solid", fgColor="11625E" if i == 1 else "EDF6F5" if i%2 == 0 else "FFFFFF")
                    cell.alignment = Alignment(vertical="center", wrap_text=True)
                ws.row_dimensions[i].height = 48 if name == "对比摘要" or name == "成长阶段" else 32
            for j in range(1, len(headers)+1):
                ws.column_dimensions[get_column_letter(j)].width = 68 if (name,j) in (
                    ("对比摘要",2), ("成长阶段",4)) else 35 if j == 1 else 21
            ws.auto_filter.ref = ws.dimensions
        book.save(path)
        return
    parts = ["""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>达摩盘 · 竞品深度分析</title><style>
body{font:15px/1.65 system-ui;color:#19354b;background:#f4f7f8;margin:4% auto;padding:0 4%;max-width:1160px}
h1{font-size:30px}h2{color:#12625e;font-size:20px;margin-top:34px}section{overflow:auto;border-radius:10px}
table{background:white;width:100%;border-collapse:collapse}th,td{text-align:left;padding:10px 14px;min-width:70px}
th{background:#125753;color:white}tr:nth-child(even){background:#eaf3f3}td:first-child{min-width:148px}
@media print{section{overflow:visible}body{font-size:10px}td,th,td:first-child{min-width:0;padding:4px}tr{break-inside:avoid}}
</style><main><h1>达摩盘 · 竞品深度分析</h1>""", escape(data["period"])]
    for title, headers, rows in sections:
        parts.append(f"<h2>{title}</h2><section><table>")
        for i, row in enumerate([headers]+rows):
            tag = "td" if i else "th"
            parts.append("<tr>"+"".join(f"<{tag}>{escape(str(display(v)))}</{tag}>" for v in row)+"</tr>")
        if not rows:
            parts.append(f'<tr><td colspan="{len(headers)}">平台未返回记录</td></tr>')
        parts.append("</table></section>")
    path.write_text("".join(parts)+"</main></html>", encoding="utf8")
