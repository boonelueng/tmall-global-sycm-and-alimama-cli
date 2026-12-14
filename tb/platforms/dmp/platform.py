"""达摩盘竞争分析的只读连接。"""
import re

from ...core.errors import ApiFailed, RiskStopped
from ...core.platform import Platform


def check_payload(client, payload, resp, label):
    # 达摩盘有时用 HTTP 200 返回排队或验证提示。不要跟随响应中的链接或记录其内容。
    if isinstance(payload, dict) and ("x5step" in payload or "rgv587_flag" in payload):
        busy = "被挤爆" in str(payload.get("ret", ""))
        message = "达摩盘提示访问拥挤，请稍后重试。" if busy else "达摩盘要求访问验证。"
        raise RiskStopped(message + " 本次已停止取数。", endpoint=label, stage="风控检查",
                          hint="稍后在达摩盘页面确认能正常查看数据。如出现验证，请在浏览器中完成。")
    info = payload.get("info") if isinstance(payload, dict) else None
    if not isinstance(info, dict) or info.get("ok") is not True:
        message = (info or {}).get("message") if isinstance(info, dict) else "响应格式不正确"
        raise ApiFailed(f"达摩盘请求失败：{message or '未返回成功状态'}", endpoint=label, stage="平台返回")


DMP = Platform(
    name="dmp",
    display="达摩盘",
    hosts={"competition": "https://dmp.advgateway.taobao.com", "audience": "https://dmp.taobao.com"},
    login_page="https://dmp.taobao.com/",
    launch_url="https://dmp.taobao.com/robots.txt",
    login_cookies=(),
    cookie_domains=("taobao.com", "dmp.taobao.com"),
    referer="https://dmp.taobao.com/index_new.html",
    expired_hints=(),
    write_re=re.compile(r"(^|/)(add|create|update|delete|remove|save|submit|bind|cancel|set|apply|edit)(/|$)", re.I),
    env_prefix="DMP",
    extension_only=True,
    readable_cookies=("_tb_token_",),
    allow_post=True,
    bridge_posts=("/api_2/analysis/insight/coverage", "/api_2/analysis/insight/tag/list",
                  re.compile(r"/api_2/analysis/tag/\d+"),
                  "/api_2/goods/grow/comparison/key/indicators",
                  "/api/subdivide/market/overview",
                  "/api/subdivide/market/item/growth",
                  "/api/subdivide/market/item/track/list",
                  "/api/competition/analysis/flow/indicator",
                  "/api/competition/analysis/flow/paid_free/structural",
                  "/api/competition/analysis/flow/investor/structural"),
    check_payload=check_payload,
)
