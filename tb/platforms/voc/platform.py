"""淘宝商品公开评价的只读连接。"""
import re

from ...core import mtop
from ...core.platform import Platform


VOC = Platform(
    name="voc",
    display="竞品评价",
    hosts={"mtop": mtop.GATEWAY},
    login_page="https://www.taobao.com/",
    launch_url="https://item.taobao.com/robots.txt",
    login_cookies=(),
    cookie_domains=("taobao.com", "item.taobao.com"),
    referer="https://item.taobao.com/",
    expired_hints=(),
    write_re=re.compile(r"update|create|delete|modify|save|add|remove|edit|submit|send|post|set|operate|publish|cancel|confirm|pay|refund", re.I),
    env_prefix="VOC",
    extension_only=True,
    readable_cookies=(*mtop.TOKEN_COOKIES, "unb"),
    build_request=lambda client, host, path, params: mtop.signed_request(client, path, params),
    check_payload=mtop.check_mtop,
)
