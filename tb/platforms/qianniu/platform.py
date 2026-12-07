"""千牛通过浏览器内的 MTOP 会话读取店铺数据。"""
import re

from ...core import mtop
from ...core.errors import ApiFailed
from ...core.platform import Platform

REFUND_PREFIX = "mtop.alibaba.refundface2.disputeservice.qianniu.pc."
LOGISTICS_GATEWAY = "https://ascp-plan-control-tower-web.dchain-api-proxy.taobao.com"
SHIPMENTS_GATEWAY = "https://wuliu2.taobao.com"


def build_request(client, host, path, params):
    if host == "mtop":
        return mtop.signed_request(client, path, params)
    return client.platform.hosts[host] + path, params, {}


def check_payload(client, payload, resp, label):
    if label.startswith(("logistics ", "shipments ")):
        if not isinstance(payload, dict) or payload.get("success") is not True:
            message = payload.get("errorMessage") if isinstance(payload, dict) else "响应格式不正确"
            raise ApiFailed(f"千牛物流查询失败：{message or '未返回成功状态'}", endpoint=label, stage="平台返回")
    else:
        mtop.check_mtop(client, payload, resp, label)


QIANNIU = Platform(
    name="qianniu",
    display="千牛",
    hosts={"mtop": mtop.GATEWAY, "logistics": LOGISTICS_GATEWAY, "shipments": SHIPMENTS_GATEWAY},
    login_page="https://myseller.taobao.com/home.htm",
    launch_url="https://myseller.taobao.com/robots.txt",
    login_cookies=(),
    cookie_domains=("taobao.com", "myseller.taobao.com"),
    referer="https://myseller.taobao.com/home.htm",
    expired_hints=(),
    write_re=re.compile(r"update|create|delete|modify|save|add|remove|edit|submit|send|post|set|operate|publish|cancel|confirm|pay|refund", re.I),
    env_prefix="QIANNIU",
    extension_only=True,
    readable_cookies=mtop.TOKEN_COOKIES,
    read_allow=tuple(f"/{REFUND_PREFIX}{name}/1.0/" for name in ("statistic", "indecator", "disputelistv2")),
    build_request=build_request,
    check_payload=check_payload,
)
