"""查找商品并分页读取公开评价和「问大家」。"""
import argparse
import html
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote

from ...core.errors import TbError
from ...core.transport import make_client
from .platform import VOC

REVIEWS = "/mtop.taobao.rate.detaillist.get/6.0/"
SEARCH = "/mtop.relationrecommend.wirelessrecommend.recommend/2.0/"
QUESTIONS = "/mtop.taobao.wdj.list.merge.search/1.0/"
QUESTION_TOPICS = {
    "使用方法": ("怎么用", "怎么吃", "如何用", "用法", "用量", "剂量", "一天", "饭前", "饭后"),
    "规格与包装": ("规格", "包装", "多少克", "几包", "几盒", "几粒", "尺寸", "多大"),
    "使用体验": ("好用", "管用", "有效", "效果", "体验", "味道", "口感", "副作用"),
    "价格与配送": ("价格", "多少钱", "划算", "发货", "快递", "物流", "包邮", "到货"),
}


def search_products(client, args):
    params = {"m": "pc", "page": args.page, "n": args.page_size, "q": quote(args.keyword.strip()),
              "qSource": "url", "tab": "all", "pageSize": args.page_size,
              "sort": "_coefp", "clientType": "h5"}
    payload = client.get("mtop", SEARCH, {"appId": "34385", "params": json.dumps(params, separators=(",", ":"))})
    if not isinstance(payload, dict) or not isinstance(payload.get("itemsArray"), list):
        raise TbError("商品搜索未返回商品列表。", endpoint=SEARCH, stage="数据检查")
    rows = []
    for card in payload["itemsArray"]:
        item_id = str(card.get("item_id", "")) if isinstance(card, dict) else ""
        if item_id.isascii() and item_id.isdecimal():
            title = html.unescape(re.sub(r"</?span\b[^>]*>", "", card.get("title") or "", flags=re.I))
            rows.append({"item_id": item_id, "title": title,
                         "shop": card.get("nick"), "price": card.get("price"),
                         "sales_label": card.get("realSales"), "promoted": card.get("isP4p"),
                         "url": f"https://item.taobao.com/item.htm?id={item_id}"})
    return {"keyword": args.keyword.strip(), "page": args.page, "rows": rows[:args.page_size]}


def read_reviews(client, args):
    payload = client.get("mtop", REVIEWS, {
        "showTrueCount": False, "auctionNumId": args.item_id, "pageNo": args.page,
        "pageSize": args.page_size, "orderType": "", "searchImpr": "-8", "expression": "",
        "skuVids": "", "rateSrc": "pc_rate_list", "rateType": "", "foldFlag": "0",
    })
    if not isinstance(payload, dict) or not isinstance(payload.get("rateList"), list):
        raise TbError("评价接口未返回评价列表。", endpoint=REVIEWS, stage="数据检查")
    fields = ("id", "feedback", "feedbackDate", "createTime", "skuValueStr", "rateType", "rateTagList",
              "rateResourceList", "reply", "append", "appendRate", "appendFeedback")
    rows = [{key: review[key] for key in fields if key in review}
            for review in payload["rateList"] if isinstance(review, dict)]
    return {"item_id": args.item_id, "page": args.page, "total": payload.get("total"),
            "has_next": payload.get("hasNext"), "reviews": rows}


def read_questions(client, item_id, page, page_size):
    payload = client.get("mtop", QUESTIONS, {
        "itemId": item_id, "page": page, "pageSize": page_size,
    })
    questions = payload.get("questionList") if isinstance(payload, dict) else None
    if questions is None and isinstance(payload, dict) and payload.get("hasNext") is False:
        total = payload.get("questionTotal")
        if isinstance(total, int) and (page - 1) * page_size >= total:
            questions = []
    if not isinstance(questions, list):
        raise TbError("「问大家」接口未返回问题列表。", endpoint=QUESTIONS, stage="数据检查")
    rows = []
    for question in questions:
        if not isinstance(question, dict):
            continue
        answers = [{"answer_id": answer.get("answerId"), "text": answer.get("answerTitle"),
                    "created_at": answer.get("gmtCreateStr") or answer.get("gmtCreate")}
                   for answer in question.get("topAnswerList") or [] if isinstance(answer, dict)]
        rows.append({"question_id": question.get("questionId"), "text": question.get("questionTitle"),
                     "created_at": question.get("gmtCreate"), "answer_count": question.get("answerCount"),
                     "top_answers": answers})
    return {"item_id": item_id, "page": page, "total": payload.get("questionTotal"),
            "has_next": payload.get("hasNext"), "questions": rows}


def batch_questions(client, args):
    products = []
    counts = {}
    for item_id in dict.fromkeys(args.item_id):
        rows = {}
        for page in range(1, args.max_pages + 1):
            result = read_questions(client, item_id, page, args.page_size)
            before = len(rows)
            for row in result["questions"]:
                key = row["question_id"] or (row["text"], row["created_at"])
                rows.setdefault(key, row)
            if result["has_next"] is False:
                break
            if result["has_next"] is not True or len(rows) == before:
                raise TbError(f"商品 {item_id} 第 {page} 页无法确认下一页，已停止读取。", stage="数据检查")
        for row in rows.values():
            text = row["text"] or ""
            topics = [topic for topic, words in QUESTION_TOPICS.items() if any(word in text for word in words)]
            row["topics"] = topics or ["其他"]
            for topic in row["topics"]:
                counts[topic] = counts.get(topic, 0) + 1
        products.append({"item_id": item_id, "pages": page, "platform_total": result["total"],
                         "complete": result["has_next"] is False, "questions": list(rows.values())})
    return {"products": products, "topic_counts": counts}


def build_parser():
    parser = argparse.ArgumentParser(prog="tb voc", description="淘宝商品公开评价，只读")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="检查取数桥和淘宝登录状态")
    reviews = sub.add_parser("reviews", help="按商品 ID 查询一页公开评价")
    questions = sub.add_parser("questions", help="按商品 ID 查询一页「问大家」和精选回答")
    for command in (reviews, questions):
        command.add_argument("--item-id", required=True, help="淘宝或天猫商品 ID")
    batch = sub.add_parser("questions-batch", help="批量读取问大家，自动翻页、去重和按问题主题汇总")
    batch.add_argument("--item-id", required=True, action="append", help="淘宝或天猫商品 ID，可重复填写")
    batch.add_argument("--max-pages", type=int, default=20, help="每个商品最多读取的页数")
    batch.add_argument("--page-size", type=int, choices=range(1, 21), default=20, metavar="1-20")
    batch.add_argument("--out", type=Path, help="保存为 JSON")
    search = sub.add_parser("search", help="按关键词查找淘宝商品")
    search.add_argument("keyword", help="商品搜索词")
    for command in (search, reviews, questions):
        command.add_argument("--page", type=int, default=1)
        command.add_argument("--page-size", type=int, choices=range(1, 21), default=20, metavar="1-20")
        command.add_argument("--out", type=Path, help="保存为 JSON")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in ("reviews", "questions") and (
        not args.item_id.isascii() or not args.item_id.isdecimal() or args.page < 1
    ):
        parser.error("--item-id 必须是数字，--page 必须至少为 1")
    if args.command == "search" and (not args.keyword.strip() or args.page < 1):
        parser.error("关键词不能为空，--page 必须至少为 1")
    if args.command == "questions-batch" and (
        args.max_pages < 1 or any(not item.isascii() or not item.isdecimal() for item in args.item_id)
    ):
        parser.error("--item-id 必须是数字，--max-pages 必须至少为 1")
    try:
        client = make_client(VOC)
        if not client.cookie("unb"):
            raise TbError("竞品评价取数桥未找到淘宝登录会话。", stage="登录检查", hint=client.login_hint)
        if args.command == "doctor":
            print("取数桥已连通，有淘宝登录会话。可以用 reviews 测试商品评价权限。")
            return 0
        if args.command == "questions":
            result = read_questions(client, args.item_id, args.page, args.page_size)
        else:
            read = {"search": search_products, "reviews": read_reviews, "questions-batch": batch_questions}
            result = read[args.command](client, args)
        output = json.dumps(result, ensure_ascii=False, indent=2)
        if args.out:
            args.out.write_text(output + "\n", encoding="utf-8")
            print(f"已写入 {args.out}。")
        else:
            print(output)
    except (TbError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0
