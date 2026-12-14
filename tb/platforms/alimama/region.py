"""万相台国际地域报表，只读。"""
import csv
import io
import json
import math
import zipfile
from datetime import date, timedelta
from pathlib import Path

LABELS = {"report-city": "城市推广报表", "region-compare": "地域近7/15/30天对比",
          "region-waste": "花费达标但无成交无加购", "region-trend": "地域投产下降",
          "region-opportunity": "达到目标投产的地域", "region-strategy": "地域投放建议报告",
          "region-export": "导出地域明细 CSV 或 ZIP"}
METRICS = {"charge": "花费", "alipayInshopAmt": "成交金额", "alipayInshopNum": "成交笔数",
           "cartInshopNum": "加购", "click": "点击", "adPv": "展现"}


def read_area(fetch, dim, start, end, window):
    rows = {}
    total = None
    while total is None or len(rows) < total:
        data = fetch(rpt_type="area", dimension=dim, start_date=str(start), end_date=str(end),
                     # 花费相同的地域可能跨页重复，先按唯一编号分页，再本地按花费排序。
                     order_field="cityId" if dim == "city" else "charge",
                     page_size=100, offset=len(rows), effect_window=window).get("data")
        if not isinstance(data, dict) or data.get("count") is None:
            raise ValueError("地域报表未返回总条数")
        count = int(data["count"])
        if total is not None and count != total:
            raise ValueError("分页期间总数变化，请重新查询")
        total = count
        page = data.get("list") or []
        if not page and total:
            raise ValueError("地域报表分页不完整")
        for r in page:
            key = r.get(dim + "Id")
            name = r.get(dim + "Name")
            if key is None or not name or str(key) in rows:
                raise ValueError("缺少地域标识或重复返回同一地域，已停止统计")
            values = {}
            for field, label in METRICS.items():
                if r.get(field) is None or not math.isfinite(float(r[field])):
                    raise ValueError(f"{name}缺少有效的{label}，无法分析")
                values[label] = round(float(r[field]), 2)
            rows[str(key)] = {"地域": name, "地域ID": str(key), **values,
                              "ROI": ratio(values["成交金额"], values["花费"])}
        if len(rows) > total:
            raise ValueError("地域条数超出平台总数")
    return dict(sorted(rows.items(), key=lambda item: -item[1]["花费"]))


def ratio(amount, cost):
    return round(amount / cost, 6) if cost > 0 else None


def analyze(periods, minimum, target):
    recent, half, month = (periods.get(n, {}) for n in (7, 15, 30))
    result = {k: [] for k in ("对比", "无成交无加购", "投产下降", "达到目标", "高花费前十")}
    for key, row in (month | half | recent).items():
        entry = {"地域": row["地域"], "地域ID": key}
        for days, group in periods.items():
            for field in ("花费", "成交金额", "成交笔数", "加购", "ROI"):
                entry[f"{days}天{field}"] = group.get(key, {}).get(field)
        now = recent.get(key)
        prev = None
        if now and key in half:
            cost = round(half[key]["花费"] - now["花费"], 2)
            amount = round(half[key]["成交金额"] - now["成交金额"], 2)
            if cost >= minimum and amount >= 0:
                prev = ratio(amount, cost)
        entry["此前8天ROI"] = prev
        result["对比"].append(entry)
        if not now or now["花费"] < minimum:
            continue
        if now["成交金额"] == now["成交笔数"] == now["加购"] == 0:
            result["无成交无加购"].append(now)
        if prev and now["ROI"] < prev * 0.5:
            result["投产下降"].append({**now, "此前8天ROI": prev})
        if now["ROI"] >= target:
            result["达到目标"].append(now)
    result["投产下降"].sort(key=lambda r: -r["花费"])
    result["达到目标"].sort(key=lambda r: -r["ROI"])
    result["无成交无加购"].sort(key=lambda r: -r["花费"])
    for r in sorted(month.values(), key=lambda r: -r["花费"])[:10]:
        if r["花费"] > 0:
            result["高花费前十"].append({**r, "建议": "复核成本" if r["ROI"] < target else "保持观察"})
    return result


def export(rows, path):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=["地域", "地域ID", *METRICS.values(), "ROI"])
    writer.writeheader()
    for row in rows:
        writer.writerow({k: "'" + v if isinstance(v, str) and v.startswith(("=", "@", "+", "-")) else v
                         for k, v in row.items()})
    content = stream.getvalue()
    if path and path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(path.stem + ".csv", content.encode("utf-8-sig"))
    elif path:
        path.write_bytes(content.encode("utf-8-sig"))
    else:
        print(content, end="")


def render(title, sections, note, limit):
    lines = ["# " + title, "", note]
    for label, rows in sections.items():
        lines.extend(["", f"## {label}（共 {len(rows)} 条）", ""])
        if not rows:
            lines.append("无符合条件的记录")
            continue
        lines.extend([" | ".join(rows[0]), " | ".join(["---"] * len(rows[0]))])
        for row in rows[:limit]:
            lines.append(" | ".join("—" if x is None else str(x) for x in row.values()))
        if limit and len(rows) > limit:
            lines.append(f"\n仅显示前 {limit} 条")
    return "\n".join(lines)


def run(args, fetch):
    cmd = args.region_cmd
    end = args.end_date or args.date or date.fromisoformat(args.yesterday)
    dim = args.dim
    if args.limit is not None and args.limit < 1:
        raise ValueError("--limit 应大于零")
    if not all(math.isfinite(x) and x > 0 for x in (args.min_cost, args.target_roi)):
        raise ValueError("最低花费和目标 ROI 必须为正数")
    if cmd == "region-export" and args.raw and args.out and args.out.suffix.lower() != ".json":
        raise ValueError("--raw 只输出 JSON，请使用 .json 文件名")
    if cmd == "region-export" and not args.raw and args.out and args.out.suffix.lower() not in (".csv", ".zip"):
        raise ValueError("导出文件请用 .csv 或 .zip")
    single = cmd in ("region-export", "report-city")
    periods = {}
    windows = {"region-waste": [7], "region-opportunity": [7], "region-trend": [7, 15]}
    for days in ([args.days] if single else windows.get(cmd, [7, 15, 30])):
        start = args.date or end - timedelta(days=days - 1)
        if start > end:
            raise ValueError("开始日期不能晚于结束日期")
        periods[days] = read_area(fetch, dim, start, end, args.window)
    if cmd == "region-export" and not args.raw:
        export(periods[args.days].values(), args.out)
        if args.out:
            print(f"已导出 {len(periods[args.days])} 条到 {args.out}")
        return
    title = LABELS[cmd] + (" · 城市" if dim == "city" else " · 省份") + f" · 截至 {end}"
    note = f"转化窗口 {args.window} 天。"
    if single:
        sections = {"明细": list(periods[args.days].values())}
        note += f"起始日 {start}。"
    else:
        sections = analyze(periods, args.min_cost, args.target_roi)
        note += (f"近7天最低花费 {args.min_cost:g} 元，目标 ROI {args.target_roi:g}。"
                 "投产下降指近7天 ROI 低于此前8天的一半，两段均需达到最低花费。"
                 "高花费前十按近30天排序。缺失值用 — 表示。建议仅供复核，近期成交可能尚未归因。")
        key = {"region-waste": "无成交无加购", "region-trend": "投产下降",
               "region-opportunity": "达到目标", "region-compare": "对比"}.get(cmd)
        if key:
            sections = {key: sections[key]}
        else:
            sections.pop("对比")
            summary = []
            for days, rows in periods.items():
                spend = round(sum(r["花费"] for r in rows.values()), 2)
                amount = round(sum(r["成交金额"] for r in rows.values()), 2)
                summary.append({"最近天数": days, "地域数": len(rows), "花费": spend,
                                "成交金额": amount, "ROI": ratio(amount, spend)})
            sections = {"各周期汇总": summary, **sections}
    if args.raw:
        text = json.dumps({"标题": title, "说明": note, "数据": sections}, ensure_ascii=False, indent=2)
    else:
        text = render(title, sections, note, args.limit)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
        print(f"已写入 {args.out}")
    else:
        print(text)


def register(sp, yesterday, fetch, campaigns, modes):
    p = sp.add_parser("region-status", help="只读查看计划投放地域")
    p.add_argument("--campaign-id")
    p.add_argument("--biz", choices=list(modes))
    p.add_argument("--raw", action="store_true")
    p.add_argument("--limit", type=int)
    p.add_argument("--out", type=Path)
    p.set_defaults(func=lambda a: status(a, campaigns, modes))

    for cmd, label in LABELS.items():
        p = sp.add_parser(cmd, help=label)
        p.set_defaults(region_cmd=cmd, yesterday=yesterday, func=lambda a: run(a, fetch), date=None, days=7,
                       dim="city", target_roi=1.0, min_cost=10.0, raw=False, limit=None)
        if cmd != "report-city":
            p.add_argument("--dim", choices=["city", "province"], default="city")
        p.add_argument("--end-date", type=date.fromisoformat, help="截止日，默认与起始日相同，未指定起始日则为昨天")
        p.add_argument("--window", type=int, choices=[1, 7, 15], default=15, help="转化窗口")
        p.add_argument("--out", type=Path)
        if cmd in ("report-city", "region-export"):
            g = p.add_mutually_exclusive_group()
            g.add_argument("--days", type=int, choices=[7, 15, 30], default=7)
            g.add_argument("--date", type=date.fromisoformat, help="自定义起始日")
        else:
            p.add_argument("--min-cost", type=float, default=10)
            p.add_argument("--target-roi", type=float, default=1)
        p.add_argument("--raw", action="store_true", help="输出完整 JSON")
        if cmd != "region-export":
            p.add_argument("--limit", type=int, help="每组显示的行数，默认全部")


def status(args, fetch, modes):
    if args.limit is not None and args.limit < 1:
        raise ValueError("--limit 应大于零")
    results = []
    for kind in ([args.biz] if args.biz else modes):
        code, label = modes[kind]
        seen = set()
        while True:
            data = fetch(biz_code=code, page_size=100, offset=len(seen),
                         adgroup_required=False).get("data") or {}
            page = data.get("list") or []
            if data.get("count") is None or (not page and data["count"]):
                raise ValueError("计划列表不完整")
            for row in page:
                cid = row.get("campaignId")
                if cid is None or cid in seen:
                    raise ValueError("计划编号缺失或重复")
                seen.add(cid)
                if args.campaign_id and str(cid) != args.campaign_id:
                    continue
                areas = row.get("launchAreaStrList") or []
                text = row.get("launchAreaStrText")
                scope = "全部" if areas == ["all"] else text or (
                    f"指定 {len(areas)} 个地域编号" if areas else "平台未返回")
                results.append({"推广": label, "计划ID": str(cid), "计划": row.get("campaignName"),
                                "地域设置": scope, "平台地域编号": areas})
            if len(seen) >= int(data["count"]):
                break
    if args.raw:
        text = json.dumps(results, ensure_ascii=False, indent=2)
    else:
        text = render("计划投放地域", {"计划": results}, "包含启用及暂停的计划。空值不代表全部。", args.limit)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
        print(f"已写入 {args.out}")
    else:
        print(text)
