"""使用取数桥读取万相台国际，只允许扩展已登记的只读接口。"""
import re

from ...core.platform import Platform
from . import session

HOST = "https://one.alimama.hk"
HOME = f"{HOST}/index.html"
BALANCE_PATH = "/settleAccount/account/getRealBalance.json"

ALIMAMA = Platform(
    name="alimama",
    display="万相台国际",
    hosts={"main": HOST, "settlement": "https://stlacct.alimama.hk", "insight": "https://dmp-gateway.alimama.hk"},
    login_page=HOME,
    launch_url=HOME,
    login_cookies=("cookie2", "unb"),
    cookie_domains=("taobao.com", "tmall.com", "alimama.hk", "one.alimama.hk"),
    session_cookie_domain=".alimama.hk",
    referer=HOME,
    expired_hints=(),
    # 读取通道拒绝的「动词前缀」：路径段以这些词开头（后接大写字母 / 下划线 / 点 / 斜杠 / 结尾）就是写操作，如 updatePart、deleteAll
    write_re=re.compile(r"(^|/)(add|create|update|delete|modify|save|remove|pause|start|stop|submit|set|cancel|batch|copy|upload|apply|bind|unbind)([A-Z_./]|$)"),
    env_prefix="ALIMAMA",
    extension_only=True,
    bridge_extension_ids=("gifdenhgccikkfbodclkdbohicghfhco",),
    bridge_port=47841,
    risk_words=("滑块", "验证码", "操作过于频繁", "请重新登录", "异常请求", "风控", "需要登录"),
    delay=(1.8, 3.5),
    warn_after=200,
    allow_post=True,
    # 与本机香港取数桥登记的 POST 接口一致。
    bridge_posts=(
        "/member/checkAccess.json", "/report/chargeSum.json", "/report/query.json",
        "/campaign/horizontal/findPage.json", "/adgroup/horizontal/findPage.json",
        "/activity/getActivityList.json",
        "/bidword/suggest/kr/list.json",
        "/cube/triggerDynamicModule.json",
    ),
    prepare=session.prepare,
    build_request=session.build_request,
    check_payload=session.check_payload,
)
