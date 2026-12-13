"""只用固定分类和计数生成报告。原句、昵称、联系方式和 ID 均不进入报告。"""
from collections import Counter
from datetime import date, datetime
import json
from pathlib import Path

from ...core.errors import TbError

TOPICS = {
    "发货时效": ("发货", "到货", "多久能到", "几天到"),
    "物流配送": ("快递", "物流", "包邮", "运费", "配送", "海关"),
    "价格优惠": ("优惠", "价格", "多少钱", "贵", "便宜", "活动", "折扣"),
    "库存规格": ("尺码", "规格", "现货", "库存", "颜色", "缺货", "补货"),
    "退换售后": ("售后", "退货", "换货", "退款", "退换", "破损"),
    "商品信息": ("材质", "用法", "怎么用", "怎么吃", "成分", "保质期", "有效期", "正品"),
}
SIGNALS = {
    "价格顾虑": ("太贵", "价格高", "便宜点", "贵了", "买不起"),
    "时效顾虑": ("等不及", "太慢", "赶不上", "来不及", "发货慢"),
    "缺货顾虑": ("没货", "缺货", "没库存"),
    "信任顾虑": ("假货", "不放心", "不敢买"),
    "放弃意向": ("不买了", "不要了", "算了", "别家买", "取消订单"),
}


def labels(text, table):
    return {name for name, phrases in table.items() if any(p in text for p in phrases)}


def flag(value):
    token = str(value).strip().lower()
    if token in ("1", "true", "是", "y"):
        return True
    if token in ("0", "false", "否", "n"):
        return False
    return None


def inspect_session(session):
    meta, messages = session.get("meta"), session.get("messages")
    if not isinstance(meta, dict) or not isinstance(messages, list) or not all(isinstance(x, dict) for x in messages):
        raise ValueError("会话格式不符，需要 fetch-recent 的 meta 和 messages。")
    buyer = meta.get("buyerNick")
    sellers = [meta.get(k) for k in ("psnNickName", "accountNick") if meta.get(k)]
    topics, risks, answers = set(), set(), set()
    buyers = replies = unknown = 0
    pending = False
    first_question = first_answer = None
    for row in sorted(messages, key=lambda m: str(m.get("gmtCreated") or "")):
        speaker = row.get("userNickFrom")
        text = str(row.get("msg") or "")
        if speaker and speaker == buyer:
            buyers += 1
            pending = True
            if buyers == 1:
                first_question = row.get("gmtCreated")
            topics.update(labels(text, TOPICS))
            risks.update(labels(text, SIGNALS))
        elif speaker and speaker in sellers:
            replies += 1
            if buyers:
                pending = False
                if first_answer is None:
                    first_answer = row.get("gmtCreated") or ""
                answers.update(labels(text, TOPICS))
        else:
            unknown += 1
    unreply = flag(meta.get("isUnReply"))
    seller_first = flag(meta.get("isSellerFst"))
    state = {True: "未回复", False: "已回复", None: "未知"}[unreply]
    origin = {True: "客服发起", False: "买家发起", None: "未知"}[seller_first]
    if not messages:
        check = "无消息，待核对"
    elif unreply:
        check = "平台标记未回复"
    elif not buyers:
        check = "未识别买家提问"
    elif pending:
        check = "末次买家发言后未识别到回复"
    elif topics and not topics.intersection(answers):
        check = "回复未匹配主题，需复核"
    else:
        check = "已识别后续回复"
    try:
        elapsed = (datetime.fromisoformat(first_answer) - datetime.fromisoformat(first_question)).total_seconds()
        wait = f"{int(elapsed)} 秒" if elapsed >= 0 else "—"
    except (TypeError, ValueError):
        wait = "—"
    return state, origin, topics, risks, check, buyers, replies, unknown, topics & answers, wait


def summarize(counter):
    return "、".join(f"{k} {v} 次" for k, v in counter.most_common()) or "无可识别记录"


def render(batches):
    states, origins, questions, risks, checks = (Counter() for _ in range(5))
    seen, dates, lines = set(), set(), []
    duplicates = 0
    for batch in batches:
        if not isinstance(batch, dict) or not isinstance(batch.get("sessions"), list):
            raise ValueError("需要 fetch-recent 导出的 JSON，会话列表字段为 sessions。")
        if batch.get("date"):
            dates.add(date.fromisoformat(str(batch["date"])).isoformat())
        for session in batch["sessions"]:
            if not isinstance(session, dict) or not isinstance(session.get("meta"), dict):
                raise ValueError("缺少会话信息。")
            key = session["meta"].get("dataId")
            if key and str(key) in seen:
                duplicates += 1
                continue
            if key:
                seen.add(str(key))
            state, origin, topics, signals, check, b, s, u, covered, wait = inspect_session(session)
            states[state] += 1
            origins[origin] += 1
            checks[check] += 1
            questions.update(sorted(topics))
            risks.update(sorted(signals))
            cols = ["、".join(sorted(group)) or "—" for group in (topics, covered, signals)]
            lines.append(f"| {len(lines)+1} | {origin} | {state} | {b}/{s}/{u} | {wait} | " +
                         " | ".join(cols) + f" | {check} |")
    report = ["# 客服咨询与流失风险复核", "", "数据日期 " + ("、".join(sorted(dates)) or "未提供"),
              f"共 {len(lines)} 个会话，按会话编号去重 {duplicates} 个。仅统计本次样本。",
              "", "## 接待情况", "", summarize(states), summarize(origins),
              "未关联评价或订单数据，无法确认满意度、实际流失或未成交原因。",
              "", "## 买家咨询和流失线索", "", "咨询主题　"+summarize(questions),
              "可能的流失因素　"+summarize(risks), "复核结果　"+summarize(checks),
              "", "每个主题按会话计一次。关键词可能受否定句和上下文影响，提及同一主题也不代表问题已解决。",
              "回复状态采用平台标记。消息数依次为买家、客服、身份未确认的消息。", "",
              "首响按第一条已识别的买家消息至下一条客服消息计算。角色或时间无法匹配时留空，未区分自动回复。", "",
              "## 会话明细", "", "| 序号 | 发起方 | 回复 | 消息数 | 首响 | 咨询主题 | 回复提及 | 流失线索 | 复核提示 |",
              "|---|---|---|---|---|---|---|---|---|", *lines, "", "## 建议", ""]
    if states["未回复"] or checks["末次买家发言后未识别到回复"]:
        report.append("- 优先复核未回复记录及末次发言，确认是否仍需跟进。")
    if risks:
        report.append(f"- 针对“{risks.most_common(1)[0][0]}”复核会话，并与询单流失及成交记录交叉核对。")
    elif questions:
        report.append(f"- 围绕“{questions.most_common(1)[0][0]}”检查商品页说明与客服答复是否一致。")
    if report[-1] == "":
        report.append("样本不足，暂不建议调整。")
    return "\n".join(report)+"\n"


def command(args):
    try:
        if args.input:
            batches = [json.loads(p.read_text(encoding="utf-8-sig")) for p in args.input]
        else:
            if not args.allow_chats:
                raise TbError("在线报告会读取聊天正文，获得用户明确授权后才可加 --allow-chats。")
            args.date = date.fromisoformat(args.date).isoformat()
            batches = [args.fetch(args)]
        report = render(batches)
        if args.out:
            if args.out.suffix.lower() != ".md":
                raise TbError("请指定 .md 报告文件。")
            with args.out.open("x", encoding="utf8") as f:
                f.write(report)
            print(f"已生成 {args.out}")
        else:
            print(report)
    except FileExistsError:
        raise TbError("文件已存在，请换一个报告文件名。") from None
    except (OSError, ValueError, TypeError):
        raise TbError("请核对日期、输入文件格式及输出目录，需要 fetch-recent 生成的 JSON。") from None


def register(sub, fetch):
    p = sub.add_parser("chat-report", help="批量生成脱敏客服质检和流失线索报告")
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", action="append", type=Path, help="已有 fetch-recent JSON，可重复")
    source.add_argument("--date", help="在线读取日期 YYYY-MM-DD，需用户同意读取正文")
    p.add_argument("--allow-chats", action="store_true", help="确认已获得用户授权读取聊天正文")
    p.add_argument("--limit", type=int, choices=range(1, 101), metavar="1-100", default=20)
    p.add_argument("--out", type=Path, help="输出到新 Markdown 文件")
    p.set_defaults(func=command, fetch=fetch)
