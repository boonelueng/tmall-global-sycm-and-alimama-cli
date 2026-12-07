"""达摩盘竞争分析的只读连接。"""
import re

from ...core.errors import ApiFailed
from ...core.platform import Platform


def check_payload(client, payload, resp, label):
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
                  re.compile(r"/api_2/analysis/tag/\d+")),
    check_payload=check_payload,
)
